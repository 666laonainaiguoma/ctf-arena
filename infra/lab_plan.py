"""Declarative network and VM plan for the first isolated CTF Arena lab.

This module contains data only (plus validation), so it can be tested without
Hyper-V. MAC addresses are fixed locally administered values within a
Hyper-V-style prefix; provisioning must apply them with
``Set-VMNetworkAdapter -StaticMacAddress``. If a MAC has to change later,
regenerate the seed ISO from the returned plan.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Mapping


SERVICES_SWITCH = "Arena-Services"
SOLVER_SWITCHES: dict[int, str] = {
    1: "Arena-Solver-1",
    2: "Arena-Solver-2",
    3: "Arena-Solver-3",
}

HOST_SERVICES_IP = "172.31.10.1"
ROUTER_SERVICES_IP = "172.31.10.254"
GATEWAY_PORT = 8080
CONTROL_PORT = 8081
TARGET_PORT = 8000

SOLVER_IDS = ("solver-a", "solver-b", "solver-c")
TARGET_PORT_FOR_SOLVER = {solver_id: TARGET_PORT for solver_id in SOLVER_IDS}

MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
ALLOWED_ROLES = {"router", "solver", "target", "setter", "judge"}


@dataclass(frozen=True)
class Interface:
    """One VM network adapter and its intended static IPv4 configuration."""

    name: str
    switch: str
    mac: str
    address: str
    gateway: str | None = None

    @property
    def ip_interface(self) -> ipaddress.IPv4Interface:
        return ipaddress.IPv4Interface(self.address)


@dataclass(frozen=True)
class VmPlan:
    name: str
    hostname: str
    role: str
    cpus: int
    memory_mb: int
    interfaces: tuple[Interface, ...]


def _mac(subnet_octet: int, host_octet: int) -> str:
    return f"00:15:5d:aa:{subnet_octet:02x}:{host_octet:02x}"


def _services_interface(host_octet: int) -> Interface:
    return Interface(
        name="svc0",
        switch=SERVICES_SWITCH,
        mac=_mac(0x10, host_octet),
        address=f"172.31.10.{host_octet}/24",
    )


def _router_solver_interface(index: int) -> Interface:
    subnet_octet = 20 + index
    return Interface(
        name=f"sol{index}",
        switch=SOLVER_SWITCHES[index],
        mac=_mac(subnet_octet, 0xFE),
        address=f"172.31.{subnet_octet}.254/24",
    )


ROUTER = VmPlan(
    name="arena-router",
    hostname="arena-router",
    role="router",
    cpus=2,
    memory_mb=1024,
    interfaces=(
        _services_interface(0xFE),
        _router_solver_interface(1),
        _router_solver_interface(2),
        _router_solver_interface(3),
    ),
)


def _make_solver(index: int, suffix: str) -> VmPlan:
    subnet_octet = 20 + index
    network = f"172.31.{subnet_octet}"
    return VmPlan(
        name=f"arena-solver-{suffix}",
        hostname=f"arena-solver-{suffix}",
        role="solver",
        cpus=2,
        memory_mb=1536,
        interfaces=(
            Interface(
                name="sol0",
                switch=SOLVER_SWITCHES[index],
                mac=_mac(subnet_octet, 0x20),
                address=f"{network}.20/24",
                gateway=f"{network}.254",
            ),
        ),
    )


def _make_target(index: int, suffix: str) -> VmPlan:
    subnet_octet = 20 + index
    network = f"172.31.{subnet_octet}"
    return VmPlan(
        name=f"arena-target-{suffix}",
        hostname=f"arena-target-{suffix}",
        role="target",
        cpus=1,
        memory_mb=768,
        interfaces=(
            Interface(
                name="sol0",
                switch=SOLVER_SWITCHES[index],
                mac=_mac(subnet_octet, 0x10),
                address=f"{network}.10/24",
            ),
        ),
    )


SOLVERS: dict[str, VmPlan] = {
    "solver-a": _make_solver(1, "a"),
    "solver-b": _make_solver(2, "b"),
    "solver-c": _make_solver(3, "c"),
}

TARGETS: dict[str, VmPlan] = {
    "solver-a": _make_target(1, "a"),
    "solver-b": _make_target(2, "b"),
    "solver-c": _make_target(3, "c"),
}

SETTER = VmPlan(
    name="arena-setter",
    hostname="arena-setter",
    role="setter",
    cpus=1,
    memory_mb=1536,
    interfaces=(_services_interface(20),),
)

JUDGE = VmPlan(
    name="arena-judge",
    hostname="arena-judge",
    role="judge",
    cpus=1,
    memory_mb=1536,
    interfaces=(_services_interface(30),),
)

VMS: dict[str, VmPlan] = {
    vm.name: vm
    for vm in (ROUTER, *SOLVERS.values(), *TARGETS.values(), SETTER, JUDGE)
}


def validate_plan(vms: Mapping[str, VmPlan] = VMS) -> None:
    """Raise ValueError if the plan has duplicate or contradictory entries."""

    seen_macs: set[str] = set()
    seen_ips: set[str] = set()
    seen_names: set[str] = set()
    seen_hostnames: set[str] = set()
    router_switches: set[str] = set()

    for key, vm in vms.items():
        if key != vm.name:
            raise ValueError(f"VM key {key!r} does not match name {vm.name!r}")
        if vm.name in seen_names or vm.role not in ALLOWED_ROLES:
            raise ValueError(f"invalid or duplicate VM name/role for {vm.name!r}")
        if vm.hostname in seen_hostnames:
            raise ValueError(f"duplicate hostname {vm.hostname!r}")
        if vm.cpus < 1 or vm.memory_mb < 256:
            raise ValueError(f"invalid resources for {vm.name!r}")
        seen_names.add(vm.name)
        seen_hostnames.add(vm.hostname)
        if not vm.interfaces:
            raise ValueError(f"VM {vm.name!r} has no interfaces")
        if vm.role in {"solver", "target"} and len(vm.interfaces) != 1:
            raise ValueError(f"{vm.role} {vm.name!r} must have exactly one interface")
        if vm.role == "router":
            router_switches.update(i.switch for i in vm.interfaces)
        local_iface_names: set[str] = set()
        for iface in vm.interfaces:
            if not MAC_RE.fullmatch(iface.mac.lower()):
                raise ValueError(f"invalid MAC {iface.mac!r} on {vm.name}")
            if iface.mac.lower() in seen_macs:
                raise ValueError(f"duplicate MAC {iface.mac}")
            seen_macs.add(iface.mac.lower())
            if iface.name in local_iface_names:
                raise ValueError(f"duplicate interface name on {vm.name}: {iface.name}")
            local_iface_names.add(iface.name)
            if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_.-]{0,14}", iface.name):
                raise ValueError(f"invalid interface name {iface.name!r}")
            iface_obj = ipaddress.IPv4Interface(iface.address)
            if iface_obj.ip in {ipaddress.IPv4Address(ip) for ip in seen_ips}:
                raise ValueError(f"duplicate IP {iface_obj.ip}")
            seen_ips.add(str(iface_obj.ip))
            if iface.gateway is not None:
                gateway = ipaddress.IPv4Address(iface.gateway)
                if gateway not in iface_obj.network:
                    raise ValueError(f"gateway {gateway} is outside {iface_obj.network} on {vm.name}")
        if vm.role == "solver":
            switch = vm.interfaces[0].switch
            if switch not in SOLVER_SWITCHES.values() or vm.interfaces[0].gateway is None:
                raise ValueError(f"solver {vm.name!r} must have a gateway on a solver switch")
        if vm.role == "target":
            switch = vm.interfaces[0].switch
            if switch not in SOLVER_SWITCHES.values():
                raise ValueError(f"target {vm.name!r} must be on a solver switch")

    for switch in SOLVER_SWITCHES.values():
        if switch not in router_switches:
            raise ValueError(f"router has no interface on {switch}")
    if SERVICES_SWITCH not in router_switches:
        raise ValueError("router has no services interface")


validate_plan()
