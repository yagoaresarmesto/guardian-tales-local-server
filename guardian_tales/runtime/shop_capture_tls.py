# SPDX-License-Identifier: Apache-2.0
"""Read game-port application data decrypted by a cooperating TLS endpoint's keys."""

import os
import shutil
import subprocess
from contextlib import ExitStack
from pathlib import Path

from .packet_reader import MAX_PACKET

GAME_PORT = 10100


def _tshark_path(explicit):
    found = shutil.which(os.fspath(explicit) if explicit is not None else "tshark")
    if found:
        return Path(found)
    if explicit is None and os.name == "nt":
        default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Wireshark/tshark.exe"
        if default.is_file():
            return default
    raise ValueError("TShark was not found. Install Wireshark or supply the TShark executable.")


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def chunks(*, pcap=None, interface=None, key_log=None, seconds=120, tshark=None):
    """Yield (TCP stream, from client, decrypted bytes) from one input, in record order."""
    if (pcap is None) == (interface is None):
        raise ValueError("Choose one capture file or one capture interface.")
    if pcap is not None and not Path(pcap).is_file():
        raise ValueError("The capture file does not exist.")
    if key_log is not None and not Path(key_log).is_file():
        raise ValueError("The TLS key log does not exist.")
    if interface is not None and (not key_log or not interface or seconds < 1):
        raise ValueError(
            "Live capture needs an interface, an endpoint TLS key log and a positive duration."
        )

    program = _tshark_path(tshark)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    options = [
        "-n",
        "-l",
        "-d",
        f"tcp.port=={GAME_PORT},tls",
        "-d",
        f"tls.port=={GAME_PORT},data",
        "-o",
        "tcp.desegment_tcp_streams:TRUE",
        "-o",
        "tcp.reassemble_out_of_order:TRUE",
        "-o",
        "tls.desegment_ssl_records:TRUE",
        "-o",
        f"tls.keylog_file:{key_log or ''}",
        "-Y",
        f'tcp.port == {GAME_PORT} && tls.app_data_proto == "Data" && data.data',
        "-T",
        "fields",
        "-e",
        "tcp.stream",
        "-e",
        "tcp.srcport",
        "-e",
        "tcp.dstport",
        "-e",
        "data.data",
    ]
    with ExitStack() as cleanup:
        capture = None
        if interface is not None:
            dumpcap = program.with_name("dumpcap" + program.suffix)
            if not dumpcap.is_file():
                raise ValueError("Live capture requires the dumpcap executable alongside TShark.")
            # Pipe directly to the decoder. TShark's regular -i mode spools to a temporary file.
            capture = subprocess.Popen(
                [
                    dumpcap,
                    "-q",
                    "-i",
                    str(interface),
                    "-f",
                    f"tcp port {GAME_PORT}",
                    "-a",
                    f"duration:{seconds}",
                    "-w",
                    "-",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            cleanup.callback(_stop, capture)
            cleanup.callback(capture.stdout.close)
        source = ["-r", "-"] if capture else ["-2", "-r", os.fspath(pcap)]
        reader = subprocess.Popen(
            [program, *options, *source],
            stdin=capture.stdout if capture else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        cleanup.callback(_stop, reader)
        cleanup.callback(reader.stdout.close)
        if capture:
            capture.stdout.close()
        decrypted = False
        while line := reader.stdout.readline(2 * MAX_PACKET + 100):
            if not line.endswith(b"\n"):
                raise ValueError("Unexpected or oversized TShark data row.")
            fields = line.rstrip(b"\r\n").split(b"\t")
            if len(fields) != 4:
                raise ValueError("Unexpected TShark data columns.")
            stream, src, dst = (int(field) for field in fields[:3])
            if (src == GAME_PORT) == (dst == GAME_PORT):
                continue
            for record in fields[3].split(b","):
                if record:
                    decrypted = True
                    yield stream, dst == GAME_PORT, bytes.fromhex(record.decode("ascii"))
        status = reader.wait()
        if capture:
            capture_status = capture.poll() if status else capture.wait()
            if capture_status not in (0, None):
                raise ValueError(
                    "Live capture failed. Check the selected interface and capture permissions."
                )
        if status:
            raise ValueError("TShark could not read the capture or decode it with these options.")
        if not decrypted:
            raise ValueError(
                "No decrypted game data. Check the interface, start before login, and use matching endpoint TLS keys."
            )
