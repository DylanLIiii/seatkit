"""Host adapters.

A host is where a seat actually runs: a terminal multiplexer, a thread in an
agent tool, a chat platform. An adapter must declare what it can do rather than
let the caller assume: some hosts accept injected content and can be woken from
outside, others can only be read when the seat itself asks.

`ring` therefore has two shapes. On a host that can be woken, it delivers. On a
host that cannot, it leaves the message in the seat's inbox and returns the
command the seat should run to collect it. The caller must handle both.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from dataclasses import dataclass
from typing import Protocol

from .config import Config, Host


@dataclass(frozen=True)
class Capabilities:
    can_inject: bool
    can_wake: bool


@dataclass(frozen=True)
class RingResult:
    delivered: bool
    detail: str
    pull_command: str | None = None
    # True when the host was asked and refused or broke, as opposed to a host
    # that cannot be woken by design. The caller still saves the message, but
    # these two must not look alike: one is a config or infrastructure fault to
    # fix, the other is normal operation.
    error: bool = False


@dataclass(frozen=True)
class SmokeResult:
    ok: bool
    detail: str


class HostAdapter(Protocol):
    name: str

    def capabilities(self) -> Capabilities: ...

    def smoke(self) -> SmokeResult: ...

    def ring(self, ref: str | None, message: str) -> RingResult: ...


class LocalHost:
    """The fallback host: the seat is a person or process on this machine.

    It cannot be woken, so ring always returns a pull command. This is the
    honest default and also the shape every "cannot inject" host degrades to.
    """

    name = "local"

    def capabilities(self) -> Capabilities:
        return Capabilities(can_inject=False, can_wake=False)

    def smoke(self) -> SmokeResult:
        return SmokeResult(ok=True, detail="local host is always available")

    def ring(self, ref: str | None, message: str) -> RingResult:
        return RingResult(
            delivered=False,
            detail="local host cannot be woken from outside",
            pull_command="seatkit digest --seat <seat>",
        )


class CommandHost:
    """A host driven by a CLI declared in config: command, smoke, capabilities.

    seatkit does not hardcode any third-party tool's command surface. The
    command and the smoke check come from `[hosts.<name>]`, and `doctor` runs
    the smoke check so a host CLI that changed under us shows up as a problem
    rather than a silent failure.
    """

    def __init__(self, host: Host) -> None:
        self._host = host
        self.name = host.name

    def capabilities(self) -> Capabilities:
        return Capabilities(can_inject=self._host.can_inject, can_wake=self._host.can_wake)

    def smoke(self) -> SmokeResult:
        if not self._host.smoke:
            return SmokeResult(
                ok=False,
                detail=f"host {self.name!r} declares no smoke command, so doctor cannot verify it",
            )
        argv = shlex.split(self._host.smoke)
        if not shutil.which(argv[0]):
            return SmokeResult(ok=False, detail=f"{argv[0]} is not on PATH")
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return SmokeResult(ok=False, detail=f"{self._host.smoke}: {exc}")
        if done.returncode != 0:
            first = (done.stderr or done.stdout or "").strip().splitlines()
            return SmokeResult(
                ok=False,
                detail=f"{self._host.smoke} exited {done.returncode}: {first[0] if first else 'no output'}",
            )
        return SmokeResult(ok=True, detail=f"{self._host.smoke} ok")

    def argv_for(self, ref: str) -> list[str]:
        """The command ring would run. Exposed so it can be asserted in tests."""
        return [*shlex.split(self._host.command or ""), ref]

    def ring(self, ref: str | None, message: str) -> RingResult:
        if not (self._host.can_wake and self._host.command and ref):
            return RingResult(
                delivered=False,
                detail=f"host {self.name!r} cannot be woken from outside",
                pull_command=f"seatkit digest --seat <seat>  # on {self.name}",
            )
        argv = self.argv_for(ref)
        stdin = None
        if self._host.message_via == "stdin":
            stdin = message
        else:
            argv.append(message)
        try:
            done = subprocess.run(
                argv, input=stdin, capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return RingResult(
                delivered=False, detail=f"{self.name} ring failed: {exc}", error=True
            )
        if done.returncode != 0:
            complaint = (done.stderr or done.stdout or "").strip()[:200] or "no output"
            return RingResult(
                delivered=False,
                detail=f"{self.name} ring exited {done.returncode}: {complaint}",
                error=True,
            )
        return RingResult(delivered=True, detail=f"delivered to {ref} on {self.name}")


def adapter(config: Config, host_name: str) -> HostAdapter:
    if host_name == "local" and host_name not in config.hosts:
        return LocalHost()
    host = config.hosts.get(host_name)
    if host is None:
        raise KeyError(f"host {host_name!r} is not declared in {config.path}")
    if host.kind == "local":
        return LocalHost()
    return CommandHost(host)
