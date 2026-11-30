"""Proves the autouse network guard in conftest.py is active (Req 12.1, 12.2)."""

import socket

import pytest

HOST = "blocked.example.invalid"


def test_network_guard_blocks_connections() -> None:
    with pytest.raises(AssertionError, match=HOST):
        socket.create_connection((HOST, 80))

    with pytest.raises(AssertionError, match=HOST):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.connect((HOST, 80))

    with pytest.raises(AssertionError, match=HOST):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.connect_ex((HOST, 80))

    with pytest.raises(AssertionError, match=HOST):
        socket.getaddrinfo(HOST, 80)
