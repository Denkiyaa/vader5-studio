#!/bin/bash
# Runs all tests plus the real kernel + udev + SDL3 check in a QEMU machine that shares this system read-only.
# Needs no root and changes nothing on this computer. Requires qemu, virtiofsd, sdl3 and KVM. SHOTS=1 prints screenshots.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'kill $fs 2>/dev/null || true; rm -rf "$work"' EXIT
/usr/lib/virtiofsd --socket-path="$work/fs" --shared-dir / --sandbox none --readonly >"$work/fs.log" 2>&1 & fs=$!
for _ in $(seq 50); do [ -S "$work/fs" ] && break; sleep 0.1; done
timeout 110 qemu-system-x86_64 -enable-kvm -cpu host -smp 6 -m 2G -nographic -no-reboot \
  -object memory-backend-memfd,id=mem,size=2G,share=on -numa node,memdev=mem \
  -chardev socket,id=fs,path="$work/fs" -device vhost-user-fs-pci,chardev=fs,tag=root \
  -kernel "/usr/lib/modules/$(uname -r)/vmlinuz" \
  -append "root=root rootfstype=virtiofs ro console=ttyS0 quiet panic=-1 ${SHOTS:+SHOTS=1} init=/bin/bash -- $here/vm_init.sh" \
  </dev/null | tee "$work/out" | tr -d '\r'
grep -q "VM-OK" "$work/out"
