#!/usr/bin/env python3
"""UDP NAT hole punching demo client using one UDP socket for all traffic."""

from __future__ import annotations

import argparse
import socket
import threading
import time
from typing import Optional, Tuple

Endpoint = Tuple[str, int]


def parse_endpoint(value: str) -> Endpoint:
    if ":" not in value:
        raise argparse.ArgumentTypeError("endpoint must be host:port")
    host, port_text = value.rsplit(":", 1)
    try:
        port = int(port_text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not host or not (0 < port < 65536):
        raise argparse.ArgumentTypeError("endpoint must be host:port with port 1-65535")
    return host, port


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="UDP NAT hole punching demo client")
    parser.add_argument("--server", required=True, type=parse_endpoint, help="server endpoint, e.g. 203.0.113.10:51888")
    parser.add_argument("--room", required=True, help="shared room id")
    parser.add_argument("--client", required=True, help="client id, e.g. A or B")
    parser.add_argument("--bind-host", default="0.0.0.0", help="local UDP bind host (default: 0.0.0.0)")
    parser.add_argument("--bind-port", type=int, default=0, help="local UDP bind port (default: random)")
    parser.add_argument("--duration", type=float, default=30.0, help="punch duration in seconds (default: 30)")
    parser.add_argument("--interval", type=float, default=0.1, help="punch interval in seconds (default: 0.1)")
    parser.add_argument("--timeout", type=float, default=0.2, help="socket receive timeout in seconds")
    return parser.parse_args()


class ClientState:
    def __init__(self) -> None:
        self.public_endpoint: Optional[Endpoint] = None
        self.peer_client_id: Optional[str] = None
        self.peer_endpoint: Optional[Endpoint] = None
        self.success = threading.Event()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.sent_count = 0
        self.first_peer_packet: Optional[Tuple[str, Endpoint]] = None


def get_local_ip_for_server(server: Endpoint) -> str:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(server)
        return probe.getsockname()[0]
    except OSError:
        return "0.0.0.0"
    finally:
        probe.close()


def receiver(sock: socket.socket, server: Endpoint, state: ClientState, room_id: str, client_id: str) -> None:
    ack_budget = 10
    while not state.stop.is_set():
        try:
            data, addr = sock.recvfrom(4096)
        except socket.timeout:
            continue
        except OSError:
            break

        text = data.decode("utf-8", errors="replace").strip()
        parts = text.split()
        if not parts:
            continue

        if addr == server and parts[0] == "REGISTERED" and len(parts) == 3:
            try:
                public = (parts[1], int(parts[2]))
            except ValueError:
                print(f"invalid REGISTERED from server: {text}", flush=True)
                continue
            with state.lock:
                state.public_endpoint = public
            print(f"server observed public endpoint: {public[0]}:{public[1]}", flush=True)

        elif addr == server and parts[0] == "PEER" and len(parts) == 4:
            try:
                peer = (parts[2], int(parts[3]))
            except ValueError:
                print(f"invalid PEER from server: {text}", flush=True)
                continue
            with state.lock:
                state.peer_client_id = parts[1]
                state.peer_endpoint = peer
            print(f"peer public endpoint: {parts[1]} {peer[0]}:{peer[1]}", flush=True)

        elif parts[0] in {"PUNCH", "PUNCH_ACK"}:
            with state.lock:
                expected_peer = state.peer_endpoint
                already_had_packet = state.first_peer_packet is not None
                if not already_had_packet:
                    state.first_peer_packet = (text, addr)

            if not already_had_packet:
                print(f"first peer packet from {addr[0]}:{addr[1]}: {text}", flush=True)
                print("DIRECT_SUCCESS", flush=True)
                state.success.set()

            # If a NAT rewrites the peer port after the server observed it, keep
            # replying to the actual source too. This is still direct UDP, not relay.
            if expected_peer is not None and ack_budget > 0:
                ack = f"PUNCH_ACK {room_id} {client_id} {ack_budget} {time.time():.6f}"
                try:
                    sock.sendto(ack.encode("utf-8"), addr)
                    if addr != expected_peer:
                        sock.sendto(ack.encode("utf-8"), expected_peer)
                except OSError as exc:
                    print(f"failed to send PUNCH_ACK: {exc}", flush=True)
                ack_budget -= 1

        else:
            print(f"ignored packet from {addr[0]}:{addr[1]}: {text}", flush=True)


def sender(sock: socket.socket, state: ClientState, room_id: str, client_id: str, duration: float, interval: float) -> None:
    deadline = time.monotonic() + duration
    seq = 0
    next_report = time.monotonic() + 1.0
    last_report_count = 0

    while time.monotonic() < deadline and not state.stop.is_set():
        with state.lock:
            peer = state.peer_endpoint
        if peer is None:
            time.sleep(0.05)
            continue

        seq += 1
        message = f"PUNCH {room_id} {client_id} {seq} {time.time():.6f}"
        try:
            sock.sendto(message.encode("utf-8"), peer)
            with state.lock:
                state.sent_count += 1
                sent_total = state.sent_count
        except OSError as exc:
            print(f"failed to send PUNCH: {exc}", flush=True)
            time.sleep(interval)
            continue

        now = time.monotonic()
        if now >= next_report:
            sent_this_second = sent_total - last_report_count
            print(f"sent per second: {sent_this_second}", flush=True)
            last_report_count = sent_total
            next_report += 1.0

        time.sleep(interval)

    state.stop.set()


def register_until_peer(sock: socket.socket, server: Endpoint, state: ClientState, room_id: str, client_id: str, local_ip: str, local_port: int) -> None:
    while not state.stop.is_set():
        with state.lock:
            if state.peer_endpoint is not None:
                return
        message = f"REGISTER {room_id} {client_id} {local_ip} {local_port} {time.time():.6f}"
        sock.sendto(message.encode("utf-8"), server)
        time.sleep(1.0)


def main() -> None:
    args = parse_args()
    server: Endpoint = args.server
    local_ip = get_local_ip_for_server(server)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((args.bind_host, args.bind_port))
    sock.settimeout(args.timeout)
    local_host, local_port = sock.getsockname()

    print(f"local UDP bind address: {local_host}:{local_port}", flush=True)

    state = ClientState()
    recv_thread = threading.Thread(target=receiver, args=(sock, server, state, args.room, args.client), daemon=True)
    send_thread = threading.Thread(target=sender, args=(sock, state, args.room, args.client, args.duration, args.interval), daemon=True)

    recv_thread.start()
    register_until_peer(sock, server, state, args.room, args.client, local_ip, local_port)
    send_thread.start()
    send_thread.join(args.duration + 2.0)
    state.stop.set()
    recv_thread.join(1.0)
    sock.close()

    with state.lock:
        total_sent = state.sent_count
    print(f"total punch packets sent: {total_sent}", flush=True)
    result = "DIRECT_SUCCESS" if state.success.is_set() else "DIRECT_FAILED"
    print(f"NAT punching result: {result}", flush=True)


if __name__ == "__main__":
    main()
