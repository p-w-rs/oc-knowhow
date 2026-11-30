/*
 * Helpers for the Microkit examples: formatted debug output and checks, header-only (no libc in a protection domain).
 *   mk_printf("%s got %lu, address %p\n", ...)   %s %c %d %i %u %x %p %%, length l or ll, width with 0 (%016lx)
 *   MK_CHECK(cond, "format", ...)                 on failure prints "<pd>: FAILED: <message> (file:line)" and spins
 * Output goes through microkit_dbg_putc (seL4_DebugPutChar), so it appears only in the debug configuration: release
 * and benchmark kernels have no CONFIG_PRINTING and every microkit_dbg_* call prints nothing.
 */
#pragma once

#include <stdarg.h>
#include <microkit.h>

static inline void mk_put_number(unsigned long long value, unsigned base, int negative, int width, char pad)
{
    char digits[24];
    int n = 0;
    do {
        unsigned d = (unsigned)(value % base);
        digits[n++] = (char)(d < 10 ? '0' + d : 'a' + d - 10);
        value /= base;
    } while (value);
    if (negative) {
        digits[n++] = '-';
    }
    for (int i = n; i < width; i++) {
        microkit_dbg_putc(pad);
    }
    while (n) {
        microkit_dbg_putc(digits[--n]);
    }
}

static inline void mk_vprintf(const char *format, va_list ap)
{
    for (const char *p = format; *p; p++) {
        if (*p != '%') {
            microkit_dbg_putc(*p);
            continue;
        }
        p++;
        char pad = ' ';
        int width = 0, longs = 0;
        if (*p == '0') {
            pad = '0';
            p++;
        }
        while (*p >= '0' && *p <= '9') {
            width = width * 10 + (*p++ - '0');
        }
        while (*p == 'l') {
            longs++;
            p++;
        }
        switch (*p) {
        case 's': {
            const char *s = va_arg(ap, const char *);
            microkit_dbg_puts(s ? s : "(null)");
            break;
        }
        case 'c':
            microkit_dbg_putc(va_arg(ap, int));
            break;
        case 'd':
        case 'i': {
            long long v = longs ? va_arg(ap, long long) : va_arg(ap, int);
            mk_put_number(v < 0 ? -(unsigned long long)v : (unsigned long long)v, 10, v < 0, width, pad);
            break;
        }
        case 'u':
        case 'x': {
            unsigned long long v = longs ? va_arg(ap, unsigned long long) : va_arg(ap, unsigned int);
            mk_put_number(v, *p == 'u' ? 10 : 16, 0, width, pad);
            break;
        }
        case 'p':
            microkit_dbg_puts("0x");
            mk_put_number((unsigned long long)(seL4_Word)va_arg(ap, void *), 16, 0, width, pad);
            break;
        case '%':
            microkit_dbg_putc('%');
            break;
        default:
            microkit_dbg_putc('?');
            if (!*p) {
                return;
            }
        }
    }
}

__attribute__((format(printf, 1, 2))) static inline void mk_printf(const char *format, ...)
{
    va_list ap;
    va_start(ap, format);
    mk_vprintf(format, ap);
    va_end(ap);
}

__attribute__((noreturn, format(printf, 3, 4))) static inline void mk_failed(const char *file, int line,
                                                                              const char *format, ...)
{
    va_list ap;
    mk_printf("%s: FAILED: ", microkit_name);
    va_start(ap, format);
    mk_vprintf(format, ap);
    va_end(ap);
    mk_printf(" (%s:%d)\n", file, line);
    for (;;) {
    }
}

#define MK_CHECK(cond, ...)                                     \
    do {                                                        \
        if (!(cond)) {                                          \
            mk_failed(__FILE_NAME__, __LINE__, __VA_ARGS__);    \
        }                                                       \
    } while (0)
