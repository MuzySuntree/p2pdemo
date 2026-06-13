#!/usr/bin/env python3
"""Minimal UDP rendezvous server for NAT hole punching demos.

The server records each client's server-observed UDP endpoint and, once two
clients join the same room, sends each client the other's public endpoint. It is
not a relay for peer PUNCH traffic.
"""

from __future__ import annotations

import argparse
import socket
import time
from dataclasses import dataclass
from typing import Dict, Tuple

Endpoint = Tuple[str, int]


@dataclass
class ClientInfo:
    room_id: str
    client_id: str
    local_ip: str
    local_port: int
    public_endpoint: Endpoint
    last_seen: float


rooms: Dict[str, Dict[str, ClientInfo]] = {}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="UDP NAT hole punching rendezvous server")
    parser.add_argument("--host", default="0.0.0.0", help="UDP host/IP to bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=51888, help="UDP port to bind (default: 51888)")
    parser.add_argument("--timeout", type=float, default=1.0, help="socket timeout in seconds")
    return parser.parse_args()


def send_text(sock: socket.socket, message: str, endpoint: Endpoint) -> None:
    sock.sendto(message.encode("utf-8"), endpoint)


def handle_register(sock: socket.socket, parts: list[str], addr: Endpoint) -> None:
    if len(parts) != 6:
        send_text(sock, "ERROR invalid REGISTER format", addr)
        print(f"invalid REGISTER from {addr}: {' '.join(parts)}", flush=True)
        return

    _, room_id, client_id, local_ip, local_port_text, _timestamp = parts
    try:
        local_port = int(local_port_text)
    except ValueError:
        send_text(sock, "ERROR invalid localPort", addr)
        print(f"invalid localPort from {addr}: {local_port_text}", flush=True)
        return

    public_ip, public_port = addr
    info = ClientInfo(
        room_id=room_id,
        client_id=client_id,
        local_ip=local_ip,
        local_port=local_port,
        public_endpoint=(public_ip, public_port),
        last_seen=time.time(),
    )

    room = rooms.setdefault(room_id, {})
    room[client_id] = info

    send_text(sock, f"REGISTERED {public_ip} {public_port}", addr)
    print(
        f"REGISTER room={room_id} client={client_id} "
        f"local={local_ip}:{local_port} public={public_ip}:{public_port}",
        flush=True,
    )

    # Match the first two distinct clients in the room. Re-send PEER on every
    # registration refresh so clients can start even if one PEER packet is lost.
    if len(room) >= 2:
        clients = list(room.values())[:2]
        first, second = clients[0], clients[1]
        notify_peer(sock, first, second)
        notify_peer(sock, second, first)


def notify_peer(sock: socket.socket, target: ClientInfo, peer: ClientInfo) -> None:
    peer_ip, peer_port = peer.public_endpoint
    message = f"PEER {peer.client_id} {peer_ip} {peer_port}"
    send_text(sock, message, target.public_endpoint)
    print(
        f"PEER room={target.room_id} target={target.client_id} "
        f"target_public={target.public_endpoint[0]}:{target.public_endpoint[1]} "
        f"peer={peer.client_id}@{peer_ip}:{peer_port}",
        flush=True,
    )


def main() -> None:
    args = parse_args()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((args.host, args.port))
    sock.settimeout(args.timeout)

    print(f"UDP rendezvous server listening on {args.host}:{args.port}", flush=True)
    try:
        while True:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except KeyboardInterrupt:
                break

            text = data.decode("utf-8", errors="replace").strip()
            parts = text.split()
            if not parts:
                continue

            if parts[0] == "REGISTER":
                handle_register(sock, parts, addr)
            else:
                # Only small control messages are acknowledged for visibility.
                # Peer PUNCH/PUNCH_ACK datagrams must go directly between clients.
                print(f"ignored non-REGISTER from {addr}: {text}", flush=True)
    finally:
        sock.close()
        print("server stopped", flush=True)


if __name__ == "__main__":
    main()
