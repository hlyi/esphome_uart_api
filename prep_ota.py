#!/usr/bin/env python3
"""Prepare a bridge for OTA updates.

Step 1: enable OTA mode through the ESPHome Native API (like toggle_ota.py).
Step 2: over SSH, disable the UART bridge, set its port (default 3232), enable it again.
"""

import os
import subprocess
import sys
import time

from toggle_ota import set_ota_state

_PARAMS_DIR = '/sys/module/rtl8196e_uart_bridge/parameters'

# Wait between the steps so the bridge has time to react.
STEP_DELAY = 0.5

_USAGE = f"""Usage: prep_ota.py <ip> [options]

Prepare the device at <ip> for OTA.

Step 1 (option --enable-ota, default: skipped):
        turn OTA mode ON through the ESPHome Native API.
Step 2: over SSH, in {_PARAMS_DIR},
        send 0 to "enable", send <bridge-port> to "port", then send 1 to "enable".
Each step waits {int(STEP_DELAY * 1000)} ms before the next one.

Options:
  --enable-ota        Run step 1 (turn OTA mode ON); skipped by default
  --bridge-port PORT  UART bridge port for step 2 (default: 3232)
  --api-port PORT     ESPHome API port (default: 6053)
  --ssh-user USER     SSH user (default: root)
  --ssh-port PORT     SSH port (default: 22)
  --ssh-password PASS SSH password (uses sshpass if given, else keys/agent)
  --rediscover        Wait 30 s after OTA mode ON before the SSH step
  --ssh-wait SECONDS  Extra wait before the SSH step (default: 0)

Examples:
  prep_ota.py 192.168.1.50
  prep_ota.py 192.168.1.50 --enable-ota
  prep_ota.py 192.168.1.50 --enable-ota --bridge-port 6053
  prep_ota.py 192.168.1.50 --ssh-user admin --ssh-password secret
"""


def _opt(name: str, default):
    if name in sys.argv:
        idx = sys.argv.index(name)
        if idx + 1 >= len(sys.argv):
            print(f'Error: {name} needs a value')
            sys.exit(2)
        return sys.argv[idx + 1]
    return default


def _ssh_host(ip: str) -> str:
    # Bracket bare IPv6 addresses so the user@host parse stays correct.
    return f'[{ip}]' if ip.count(':') > 1 else ip


def _ssh_run(ip: str, user: str, port: int, password: str | None, remote: str) -> str:
    cmd = [
        'ssh',
        '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'ConnectTimeout=10',
        '-p', str(port),
        f'{user}@{_ssh_host(ip)}',
        remote,
    ]
    env = dict(os.environ)
    if password:
        cmd = ['sshpass', '-e'] + cmd
        env['SSHPASS'] = password

    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        detail = result.stderr.strip() or f'exit code {result.returncode}'
        raise RuntimeError(f'SSH step failed ({remote}): {detail}')
    return result.stdout.strip()


def prep_uart_bridge(ip: str, user: str, port: int, password: str | None, bridge_port: int) -> None:
    steps = [
        f'cd {_PARAMS_DIR} && echo 0 > enable',
        f'cd {_PARAMS_DIR} && echo {bridge_port} > port',
        f'cd {_PARAMS_DIR} && echo 1 > enable',
    ]

    for index, remote in enumerate(steps):
        if index:
            time.sleep(STEP_DELAY)
        _ssh_run(ip, user, port, password, remote)
        print(f'  ok: {remote.split("&& ")[-1]}')

    time.sleep(STEP_DELAY)
    state = _ssh_run(
        ip, user, port, password,
        f'cd {_PARAMS_DIR} && echo "enable=$(cat enable) port=$(cat port)"',
    )
    print(f'  now: {state}')


def main() -> None:
    if '-h' in sys.argv or '--help' in sys.argv or len(sys.argv) < 2:
        print(_USAGE, end='')
        return

    ip = sys.argv[1]
    bridge_port = int(_opt('--bridge-port', 3232))
    api_port = int(_opt('--api-port', 6053))
    ssh_user = _opt('--ssh-user', 'root')
    ssh_port = int(_opt('--ssh-port', 22))
    ssh_password = _opt('--ssh-password', None)
    enable_ota = '--enable-ota' in sys.argv
    ssh_wait = float(_opt('--ssh-wait', 30 if '--rediscover' in sys.argv else 0))

    if enable_ota:
        print(f'=== Step 1: enable OTA mode on {ip}:{api_port} ===')
        try:
            set_ota_state(f'{ip}:{api_port}', True)
        except (RuntimeError, OSError) as err:
            print(f'Error: {err}')
            sys.exit(1)

        if ssh_wait > 0:
            print(f'Waiting {ssh_wait:g} s before the SSH step...')
        time.sleep(max(ssh_wait, STEP_DELAY))
    else:
        print('Step 1 skipped (add --enable-ota to turn OTA mode ON).')

    print(f'=== Step 2: set UART bridge parameters on {ip} ===')
    try:
        prep_uart_bridge(ip, ssh_user, ssh_port, ssh_password, bridge_port)
    except (RuntimeError, FileNotFoundError) as err:
        print(f'Error: {err}')
        sys.exit(1)

    if enable_ota:
        print(f'Done: OTA mode ON, UART bridge set to port {bridge_port}.')
    else:
        print(f'Done: UART bridge set to port {bridge_port}.')


if __name__ == '__main__':
    main()
