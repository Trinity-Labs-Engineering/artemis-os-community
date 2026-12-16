#!/usr/bin/env python3
"""Back up, configure, or restore the XR18's six Aux routes for relay QC.

The computer must already be connected to the mixer's network. When the wired
LAN uses the same subnet, --interface wlan0 keeps OSC on the mixer Wi-Fi.
OSC specification: https://cdn-media.empowertribe.com/fa303061bf2f48a7b07eba14e1c82271/X%20AIR%20Remote%20Control%20Protocol.pdf
Source enumeration: Behringer parameters.txt, mirrored in Jbithell/xr-meters.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import socket
import struct
import time


def osc_string(value):
    raw = value.encode() + b'\0'
    return raw + b'\0' * (-len(raw) % 4)


def packet(path, value=None):
    return osc_string(path) + (osc_string(',') if value is None else osc_string(',i') + struct.pack('>i', value))


def decode(raw):
    def word(offset):
        end = raw.index(0, offset)
        return raw[offset:end].decode(), (end + 4) // 4 * 4
    path, offset = word(0)
    tags, offset = word(offset)
    values = []
    for tag in tags[1:]:
        if tag == 's':
            value, offset = word(offset)
        elif tag in ('i', 'f'):
            value = struct.unpack_from('>' + tag, raw, offset)[0]
            offset += 4
        else:
            raise ValueError(f'Unsupported OSC reply type {tag!r}')
        values.append(value)
    return path, values


class Mixer:
    def __init__(self, host, interface=None):
        self.peer = (host, 10024)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if interface:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b'\0')
        self.socket.bind(('0.0.0.0', 0))
        self.socket.settimeout(.4)

    def get(self, path):
        for _ in range(3):
            self.socket.sendto(packet(path), self.peer)
            deadline = time.monotonic() + .8
            while time.monotonic() < deadline:
                try:
                    raw, peer = self.socket.recvfrom(16384)
                except socket.timeout:
                    break
                if peer[0] != self.peer[0]:
                    continue
                address, values = decode(raw)
                if address == path:
                    return values
        raise TimeoutError(f'No response to {path} from XR18 at {self.peer[0]}')

    def set(self, path, value):
        for _ in range(3):
            self.socket.sendto(packet(path, value), self.peer)
            time.sleep(.02)
            if self.get(path) == [value]:
                return
        raise RuntimeError(f'XR18 did not confirm {path} = {value}')

    def routes(self):
        return {f'/routing/{kind}/{i:02d}': self.get(f'/routing/{kind}/{i:02d}')
                for kind, count in (('aux', 6), ('usb', 8)) for i in range(1, count + 1)}

    def apply_aux(self, routes):
        for i in range(1, 7):
            path = f'/routing/aux/{i:02d}'
            source, tap = routes[path]
            if not (type(source) is int and 0 <= source <= 55 and type(tap) is int and 0 <= tap <= 10):
                raise ValueError(f'Invalid Aux routing: {path}: {routes[path]}')
        for i in range(1, 7):
            path = f'/routing/aux/{i:02d}'
            source, tap = routes[path]
            self.set(path + '/src', source)
            self.set(path + '/pos', tap)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('snapshot', 'configure', 'restore'))
    parser.add_argument('backup', type=Path, help='JSON backup; configure/snapshot refuse to overwrite it')
    parser.add_argument('--host', default='192.168.1.1')
    parser.add_argument('--interface', help='Network interface, e.g. wlan0')
    args = parser.parse_args()
    mixer = Mixer(args.host, args.interface)
    try:
        info = mixer.get('/xinfo')
        if len(info) < 3 or info[2] not in ('XR18', 'X18'):
            raise RuntimeError(f'Expected XR18/X18, got {info}')
        if args.action == 'restore':
            backup = json.loads(args.backup.read_text())
            if backup.get('mixer') and backup['mixer'][1:3] != info[1:3]:
                raise RuntimeError('Backup belongs to a different mixer')
            mixer.apply_aux(backup.get('routes', backup))
        else:
            before = mixer.routes()
            args.backup.parent.mkdir(parents=True, exist_ok=True)
            with args.backup.open('x') as stream:
                json.dump({'mixer': info, 'routes': before}, stream, indent=2)
            if args.action == 'configure':
                for i in range(1, 9):
                    if before[f'/routing/usb/{i:02d}'] != [i - 1, 0]:
                        raise RuntimeError(f'USB capture {i} must use physical Input {i}, AIN tap')
                try:
                    mixer.apply_aux({f'/routing/aux/{i:02d}': [37 + i, 0] for i in range(1, 7)})
                except Exception:
                    mixer.apply_aux(before)
                    raise
        print(json.dumps({'mixer': info, 'action': args.action, 'routes': mixer.routes()}, indent=2))
    finally:
        mixer.socket.close()


if __name__ == '__main__':
    main()
