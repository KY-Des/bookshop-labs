"""Запускает пять сервисов, заглушку брокера и единый публичный Gateway."""

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

targets = {
    "broker": "mocks.broker:app",
    "catalog": "services.catalog:app",
    "inventory": "services.inventory:app",
    "payment": "services.payment:app",
    "order": "services.order:app",
    "notification": "services.notification:app",
    "gateway": "services.gateway:app",
}


def tcp_ports(public_port: int) -> dict[str, int]:
    """Резервирует разные номера локальных портов для интеграционных тестов."""
    taken = {"gateway": public_port}
    sockets = []
    try:
        for name in targets:
            if name == "gateway":
                continue
            sock = socket.socket()
            sockets.append(sock)
            sock.bind(("127.0.0.1", 0))
            while sock.getsockname()[1] == public_port:
                sock.close()
                sock = socket.socket()
                sockets.append(sock)
                sock.bind(("127.0.0.1", 0))
            taken[name] = sock.getsockname()[1]
    finally:
        for sock in sockets:
            sock.close()
    return taken


def launch(socket_dir: str | None, data_dir: Path, port: int):
    processes = {}
    local_ports = {"gateway": port} if socket_dir else tcp_ports(port)
    env = dict(os.environ, DATA_DIR=str(data_dir))
    if socket_dir:
        env["LAB_SOCKET_DIR"] = socket_dir
    else:
        env.pop("LAB_SOCKET_DIR", None)
        env.update({name.upper() + "_URL": f"http://127.0.0.1:{bound}" for name, bound in local_ports.items()})
    try:
        for name, target in targets.items():
            binding = ["--host", "127.0.0.1", "--port", str(local_ports[name])] if name in local_ports else [
                "--uds", str(Path(socket_dir) / f"{name}.sock"),
            ]
            processes[name] = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", target, *binding, "--no-access-log"], env=env,
                cwd=Path(__file__).resolve().parent,
            )
        return processes, local_ports
    except BaseException:
        shutdown(processes)
        raise


def shutdown(processes):
    for process in processes.values():
        if process.poll() is None:
            process.terminate()
    for process in processes.values():
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def wait_until_ready(processes, socket_dir, local_ports):
    for name in targets:
        unix_socket = None if name in local_ports else str(Path(socket_dir) / f"{name}.sock")
        url = f"http://127.0.0.1:{local_ports[name]}/health" if name in local_ports else "http://service/health"
        with httpx.Client(timeout=0.4, trust_env=False, transport=httpx.HTTPTransport(uds=unix_socket)) as client:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if processes[name].poll() is not None:
                    raise RuntimeError(f"{name} завершился при запуске.")
                try:
                    if client.get(url).status_code == 200:
                        break
                except httpx.RequestError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError(f"{name} не ответил на /health.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8094)
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent / ".data")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="bookshop-", dir="/tmp") as sockets:
        processes, local_ports = launch(sockets, args.data_dir.resolve(), args.port)
        try:
            wait_until_ready(processes, sockets, local_ports)
            print(f"Gateway готов: http://127.0.0.1:{args.port}", flush=True)
            while all(process.poll() is None for process in processes.values()):
                time.sleep(0.5)
            raise RuntimeError("Один из процессов остановился. Проверьте сообщения выше.")
        except KeyboardInterrupt:
            print("\nОстанавливаем сервисы.")
        finally:
            shutdown(processes)


if __name__ == "__main__":
    main()
