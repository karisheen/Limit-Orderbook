"""Process-local loopback audit fence for authored fixtures, not an OS sandbox."""

import ipaddress
import socket
import sys


def deny_network():
    def loopback(host):
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def audit(event, args):
        if event in {
            "socket.gethostbyname",
            "socket.gethostbyaddr",
            "socket.getaddrinfo",
        }:
            if args[0] is not None and not loopback(args[0]):
                raise PermissionError("CONTROLLED fixture denies external DNS")
        elif event in {"socket.connect", "socket.bind", "socket.sendto"}:
            sock, address = args[0], args[-1]
            if sock.family in {socket.AF_INET, socket.AF_INET6}:
                if not isinstance(address, tuple) or not loopback(address[0]):
                    raise PermissionError(
                        "CONTROLLED fixture denies non-loopback socket"
                    )
            elif event != "socket.bind":
                raise PermissionError(
                    "CONTROLLED fixture denies external socket endpoints"
                )
        elif event == "socket.getnameinfo" and not args[1] & socket.NI_NUMERICHOST:
            raise PermissionError("CONTROLLED fixture denies reverse DNS")

    sys.addaudithook(audit)
