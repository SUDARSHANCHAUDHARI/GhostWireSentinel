"""Collect outbound connection information using common host commands."""

from __future__ import annotations

import subprocess


def collect_connections() -> list[dict[str, str]]:
    """Return active network connection metadata."""
    commands = [
        ["ss", "-tunp"],
        ["netstat", "-tunp"],
    ]
    output = ""
    tool = ""
    for command in commands:
        try:
            result = subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
            )
            output = result.stdout
            tool = command[0]
            break
        except (OSError, subprocess.CalledProcessError):
            continue
    return parse_connections(output, tool)


def parse_connections(output: str, tool: str) -> list[dict[str, str]]:
    """Parse `ss -tunp` or `netstat -tunp` output into connection records."""
    connections: list[dict[str, str]] = []
    for line in output.splitlines():
        if not line or line.lower().startswith(("state", "proto", "netid", "active")):
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        if tool == "ss":
            # Netid State Recv-Q Send-Q Local Peer [Process]
            if len(parts) < 6:
                continue
            state, local, remote = parts[1], parts[4], parts[5]
            process = " ".join(parts[6:])
        else:
            # Proto Recv-Q Send-Q Local Foreign [State] PID/Program (udp has no State)
            local, remote = parts[3], parts[4]
            is_tcp = parts[0].lower().startswith("tcp")
            state = parts[5] if is_tcp and len(parts) > 5 else ""
            process = " ".join(parts[6:] if is_tcp else parts[5:])
        connections.append(
            {
                "protocol": parts[0],
                "state": state,
                "local": local,
                "remote": remote,
                "process": process,
            }
        )
    return connections
