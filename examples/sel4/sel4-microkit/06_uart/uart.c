/*
 * A device driver in a protection domain: it owns the console UART's registers and its receive interrupt, reads what
 * is typed and echoes it in upper case.
 *   - Registers: on AArch64 (PL011) and RISC-V (16550) a memory region at the device's physical address, mapped
 *     uncached, whose virtual address the tool writes into uart_base. On x86-64 the 16550 at COM1 is reached through
 *     I/O ports: an I/O port capability, used with microkit_x86_ioport_read_8/write_8.
 *   - Interrupt: the kernel turns it into a signal on the PD's notification, so it arrives in notified() on the
 *     <irq>'s id. The kernel masks the interrupt until the driver acknowledges it (except on RISC-V, where it never
 *     masks, and with a GICv3): drain the device first, then acknowledge, or the still-raised line interrupts again at
 *     once.
 *   - With the receive FIFO on, several characters can arrive per interrupt, so the handler reads until the FIFO is
 *     empty; an interrupt can also find nothing left to read.
 * The kernel's debug output (microkit_dbg_puts) goes to the same UART; the echo is written to the transmit register
 * directly.
 */
#include <microkit.h>
#include <mk_ex.h>

seL4_Word uart_irq; /* setvar_id: the channel the interrupt arrives on */

#if defined(CONFIG_ARCH_AARCH64)
/* ARM PL011: 32-bit registers */
seL4_Word uart_base;
#define PL011_DR 0x00
#define PL011_FR 0x18
#define PL011_FR_RXFE (1 << 4)  /* receive FIFO empty */
#define PL011_FR_TXFF (1 << 5)  /* transmit FIFO full */
#define PL011_LCR_H 0x2c
#define PL011_LCR_H_FEN (1 << 4)
#define PL011_IMSC 0x38
#define PL011_IMSC_RXIM (1 << 4) /* receive: FIFO at its trigger level */
#define PL011_IMSC_RTIM (1 << 6) /* receive timeout: data waiting below the trigger level */
#define REG(offset) (*(volatile seL4_Uint32 *)(uart_base + (offset)))

static const char *device = "PL011";
static void uart_init(void)
{
    REG(PL011_LCR_H) |= PL011_LCR_H_FEN;
    REG(PL011_IMSC) |= PL011_IMSC_RXIM | PL011_IMSC_RTIM;
}
static int uart_rx_ready(void) { return !(REG(PL011_FR) & PL011_FR_RXFE); }
static char uart_getc(void) { return (char)(REG(PL011_DR) & 0xff); }
static void uart_putc(char c)
{
    while (REG(PL011_FR) & PL011_FR_TXFF) {
    }
    REG(PL011_DR) = (seL4_Uint8)c;
}

#else
/* 16550: 8-bit registers, at consecutive bytes (QEMU's RISC-V virt board) or I/O ports (x86 COM1) */
#define NS16550_RBR 0 /* receive buffer (read) */
#define NS16550_THR 0 /* transmit holding register (write) */
#define NS16550_IER 1
#define NS16550_IER_ERBFI (1 << 0) /* interrupt when received data is available */
#define NS16550_FCR 2
#define NS16550_FCR_ENABLE (1 << 0)    /* FIFOs on, receive trigger level 1 byte (bits 7:6 = 0) */
#define NS16550_FCR_CLEAR_RX (1 << 1)
#define NS16550_LSR 5
#define NS16550_LSR_DR (1 << 0)   /* data ready */
#define NS16550_LSR_THRE (1 << 5) /* transmit holding register empty */
#if defined(CONFIG_ARCH_RISCV)
seL4_Word uart_base;
static const char *device = "16550";
static seL4_Uint8 in8(seL4_Word reg) { return *(volatile seL4_Uint8 *)(uart_base + reg); }
static void out8(seL4_Word reg, seL4_Uint8 value) { *(volatile seL4_Uint8 *)(uart_base + reg) = value; }
#elif defined(CONFIG_ARCH_X86_64)
seL4_Word com1_id, com1_addr; /* setvar_id and setvar_addr of the <ioport> */
static const char *device = "16550 at COM1";
static seL4_Uint8 in8(seL4_Word reg) { return microkit_x86_ioport_read_8(com1_id, com1_addr + reg); }
static void out8(seL4_Word reg, seL4_Uint8 value) { microkit_x86_ioport_write_8(com1_id, com1_addr + reg, value); }
#endif
static void uart_init(void)
{
    out8(NS16550_FCR, NS16550_FCR_ENABLE | NS16550_FCR_CLEAR_RX);
    out8(NS16550_IER, NS16550_IER_ERBFI);
}
static int uart_rx_ready(void) { return in8(NS16550_LSR) & NS16550_LSR_DR; }
static char uart_getc(void) { return (char)in8(NS16550_RBR); }
static void uart_putc(char c)
{
    while (!(in8(NS16550_LSR) & NS16550_LSR_THRE)) {
    }
    out8(NS16550_THR, (seL4_Uint8)c);
}
#endif

static char line[64];
static seL4_Word length, characters, interrupts, empty;

void init(void)
{
    uart_init();
    mk_printf("uart: ready: %s receive interrupts on, arriving on channel %lu; type a line\n", device, uart_irq);
}

static void received(char c)
{
    characters++;
    if (c != '\r' && c != '\n') {
        if (length < sizeof line - 1) {
            line[length++] = c;
        }
        uart_putc(c >= 'a' && c <= 'z' ? c - ('a' - 'A') : c);
        return;
    }
    uart_putc('\r');
    uart_putc('\n');
    line[length] = 0;
    mk_printf("uart: received \"%s\" and a line end: %lu characters in %lu interrupt%s (%lu found nothing to read)\n",
              line, characters, interrupts, interrupts == 1 ? "" : "s", empty);
    const char *want = "hello seL4";
    seL4_Word i = 0;
    while (want[i] && line[i] == want[i]) {
        i++;
    }
    MK_CHECK(!want[i] && !line[i], "unexpected line");
    MK_CHECK(interrupts >= 1 && interrupts - empty <= characters, "interrupt counts");
    mk_printf("uart: OK\n");
    length = 0;
}

void notified(microkit_channel ch)
{
    MK_CHECK(ch == uart_irq, "notification on channel %u", ch);
    interrupts++;
    int got = 0;
    while (uart_rx_ready()) {
        received(uart_getc());
        got = 1;
    }
    if (!got) {
        empty++;
    }
    microkit_irq_ack(ch);
}
