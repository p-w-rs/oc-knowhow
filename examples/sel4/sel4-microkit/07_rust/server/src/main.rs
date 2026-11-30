//! A protection domain in Rust (rust-sel4's sel4-microkit crate): the same event loop as libmicrokit's, written in
//! Rust. #[protection_domain] supplies the entry point, init() returns the handler, and the handler's methods are the
//! entry points: notified() gets the set of channels that signalled, protected() a protected procedure call.
//! Values the Microkit tool writes into the ELF (setvar_id, setvar_vaddr) are statics declared with var! and
//! memory_region_symbol!, which put them in .data so that they have bytes in the file to patch.

#![no_std]
#![no_main]

use core::ptr::NonNull;

use sel4_microkit::{
    Channel, ChannelSet, Handler, Infallible, MessageInfo, debug_println, get_mr, memory_region_symbol,
    protection_domain, set_mr, var,
};

const LABEL_ADD: u64 = 1;
const LABEL_REVERSE: u64 = 2;

#[protection_domain]
fn init() -> Server {
    let client = Channel::new(*var!(client_channel: usize = 0));
    let shared = memory_region_symbol!(shared: *mut [u8], n = 0x1000);
    debug_println!(
        "server (Rust): init, the client is channel {} here, shared memory at {:p}",
        client.index(),
        shared.as_ptr() as *const u8
    );
    Server { client, shared, calls: 0 }
}

struct Server {
    client: Channel,
    shared: NonNull<[u8]>,
    calls: usize,
}

impl Handler for Server {
    type Error = Infallible;

    fn protected(&mut self, channel: Channel, msg_info: MessageInfo) -> Result<MessageInfo, Self::Error> {
        assert_eq!(channel, self.client);
        self.calls += 1;
        match msg_info.label() {
            LABEL_ADD => {
                set_mr(0, get_mr(0) + get_mr(1));
                Ok(MessageInfo::new(0, 1))
            }
            LABEL_REVERSE => {
                let length = get_mr(0) as usize;
                assert!(length <= self.shared.len());
                // The caller is blocked in its call until this returns, so nothing else touches the region meanwhile.
                let bytes = unsafe { &mut self.shared.as_mut()[..length] };
                bytes.reverse();
                set_mr(0, length as u64);
                Ok(MessageInfo::new(0, 1))
            }
            label => panic!("unknown label {label}"),
        }
    }

    fn notified(&mut self, channels: ChannelSet) -> Result<(), Self::Error> {
        assert!(channels.contains(self.client));
        debug_println!("server (Rust): notified after {} calls; notifying back", self.calls);
        self.client.notify();
        Ok(())
    }
}
