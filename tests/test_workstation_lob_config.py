"""Private launcher preferences never implicitly authorize or restore live work."""

from dataclasses import FrozenInstanceError
import os
from pathlib import Path
import subprocess

import pytest

from src.workstation import lob_config
from src.workstation.cli import parser
from src.workstation.lob_config import Config, display_url, open_browser


PRIMARY = "hyperliquid:info:perpetual:BTC"
_AUTHORITY = (
    'venues = ["hyperliquid", "coinbase", "kraken", "gemini"]\n'
    "confirm_personal_display = true\n"
)


def private_config(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    return path


def test_missing_config_is_inert_and_replay_is_authored(tmp_path):
    config = Config.load(tmp_path / "missing.toml")
    assert config == Config()
    with pytest.raises(ValueError, match=r"confirmation.*~/\.config/lob/config\.toml"):
        config.require_live()
    with pytest.raises(ValueError, match="confirmation"):
        config.display_args("live")
    args = parser().parse_args(config.display_args("replay"))
    assert args.authored and args.authorized_venue == []
    assert args.primary is None and not args.confirm_personal_display
    assert args.duration_seconds is None and args.replay == []
    assert args.port == 8026
    assert display_url("live", config.port) == "http://127.0.0.1:8028/"
    assert (
        display_url("replay", config.replay_port)
        == "http://127.0.0.1:8026/?study=reservoir"
    )
    with pytest.raises(FrozenInstanceError):
        config.port = 9000


def test_live_args_use_exact_authority_without_restoring_watchlists(tmp_path):
    config = Config.load(
        private_config(
            tmp_path,
            _AUTHORITY
            + "port = 9001\nreplay_port = 9002\nduration_seconds = 120\n"
            + 'primary = "kraken:spot-v2:spot:BTC/USD"\n'
            + '[watchlists]\nBTC = ["hyperliquid:info:perpetual:BTC", "gemini:ws-v1:spot:BTCUSD"]\n',
        )
    )
    args = parser().parse_args(config.display_args("live"))
    assert args.authorized_venue == ["hyperliquid", "coinbase", "kraken", "gemini"]
    assert args.primary == "kraken:spot-v2:spot:BTC/USD"
    assert args.confirm_personal_display and not args.authored
    assert args.port == 9001 and args.duration_seconds == 120
    assert not args.coinbase_us_perps and not args.perpfinder
    assert config.watchlists == {"BTC": (PRIMARY, "gemini:ws-v1:spot:BTCUSD")}
    assert "gemini:ws-v1:spot:BTCUSD" not in config.display_args("live")
    assert (
        display_url("replay", config.replay_port)
        == "http://127.0.0.1:9002/?study=reservoir"
    )


def test_attestation_cannot_authorize_implicit_default_venues(tmp_path):
    with pytest.raises(ValueError, match="explicitly named venues"):
        Config.load(private_config(tmp_path, "confirm_personal_display = true\n"))
    with pytest.raises(ValueError, match="explicitly named venues"):
        Config(confirm_personal_display=True).require_live()
    config = Config.load(private_config(tmp_path, 'venues = ["hyperliquid"]\n'))
    with pytest.raises(ValueError, match=r"confirmation.*~/\.config/lob/config\.toml"):
        config.require_live()


@pytest.mark.parametrize(
    "content",
    [
        "port = true",
        "port = 1023",
        "port = 65536",
        "port = 8026",
        'port = "8028"',
        "replay_port = false",
        "replay_port = 8028",
        "duration_seconds = false",
        "duration_seconds = 0",
        "duration_seconds = 28801",
        "duration_seconds = 1.5",
        'workspace = "other"',
        "workspace = []",
        'confirm_personal_display = "true"',
        'venues = "hyperliquid"',
        'venues = ["hyperliquid", "hyperliquid"]',
        "venues = []",
        "venues = [1]",
        'venues = ["binance-us"]',
        'venues = ["binance"]',
        'venues = ["perpfinder"]',
        "primary = 1",
        'primary = ""',
        'primary = "secret\\nvalue"',
        'browser = "/usr/bin/open"',
        'browser = "--args"',
        'browser = "https://example.com"',
        'browser = "Safari; echo secret"',
        "browser = false",
        "watchlists = []",
        '[watchlists]\nBTC = "hyperliquid:info:perpetual:BTC"',
        "[watchlists]\nBTC = []",
        "[watchlists]\nBTC = [true]",
        '[watchlists]\n"bad name" = ["hyperliquid:info:perpetual:BTC"]',
        '[watchlists]\n"café" = ["hyperliquid:info:perpetual:BTC"]',
        '[watchlists]\nBTC = ["hyperliquid:info:perpetual:BTC", "hyperliquid:info:perpetual:BTC"]',
    ],
)
def test_config_rejects_wrong_types_and_unsupported_values(tmp_path, content):
    with pytest.raises(ValueError):
        Config.load(private_config(tmp_path, content))


@pytest.mark.parametrize(
    "content",
    [
        'credential = "DO_NOT_ECHO_THIS"',
        'primary = "DO_NOT_ECHO_THIS',
        '"DO_NOT_ECHO_THIS" = true',
        '[watchlists]\n"DO_NOT_ECHO_THIS!" = ["bad"]',
    ],
)
def test_errors_do_not_echo_unchecked_config(tmp_path, content):
    with pytest.raises(ValueError) as caught:
        Config.load(private_config(tmp_path, content))
    assert "DO_NOT_ECHO_THIS" not in str(caught.value)


@pytest.mark.parametrize(
    "identity",
    [
        "coinbase:advanced-trade:spot:BTC-USDC",
        "coinbase:advanced-cde:perpetual:BIP-20DEC30-CDE",
        "binance-us:spot-v3:spot:BTCUSDT",
        "hyperliquid:info:perpetual:xyz:BTC",
        "kraken:spot-v2:spot:BTCUSD",
        "gemini:ws-v1:spot:btcusd",
        "not-an-exact-native-id",
    ],
)
@pytest.mark.parametrize("target", ["primary", "watchlist"])
def test_exact_identity_validation_is_live_only(tmp_path, identity, target):
    content = _AUTHORITY
    if target == "primary":
        content += f'primary = "{identity}"\n'
    else:
        content += f'[watchlists]\nBTC = ["{identity}"]\n'
    config = Config.load(private_config(tmp_path, content))
    assert config.display_args("replay") == ["display", "--authored", "--port", "8026"]
    with pytest.raises(ValueError, match="exact native IDs"):
        config.require_live()


def test_only_named_venues_can_supply_watch_ids(tmp_path):
    config = Config.load(
        private_config(
            tmp_path,
            'venues = ["hyperliquid"]\nconfirm_personal_display = true\n'
            '[watchlists]\nBTC = ["kraken:spot-v2:spot:BTC/USD"]\n',
        )
    )
    with pytest.raises(ValueError, match="named venues"):
        config.require_live()


def test_watchlist_capacity_accepts_exact_admitted_ids(tmp_path):
    ids = ", ".join(f'"hyperliquid:info:perpetual:BTC{i}"' for i in range(48))
    config = Config.load(
        private_config(tmp_path, _AUTHORITY + f"[watchlists]\nBTC = [{ids}]\n")
    )
    config.require_live()
    assert config.watchlists["BTC"] == tuple(
        f"hyperliquid:info:perpetual:BTC{i}" for i in range(48)
    )


def test_invalid_utf8_config_is_rejected(tmp_path):
    path = private_config(tmp_path, "")
    path.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="UTF-8 TOML"):
        Config.load(path)


def test_watchlist_and_file_bounds(tmp_path):
    ids = ", ".join(f'"hyperliquid:info:perpetual:BTC{i}"' for i in range(49))
    with pytest.raises(ValueError, match="1..48"):
        Config.load(private_config(tmp_path, f"[watchlists]\nBTC = [{ids}]\n"))
    sets = "\n".join(f'list{i} = ["{PRIMARY}"]' for i in range(17))
    with pytest.raises(ValueError, match="at most 16"):
        Config.load(private_config(tmp_path, f"[watchlists]\n{sets}\n"))
    with pytest.raises(ValueError, match="64 KiB"):
        Config.load(private_config(tmp_path, "#" * 65537))


@pytest.mark.parametrize("mode", [0o644, 0o660, 0o700, 0o4600])
def test_nonprivate_or_executable_config_is_rejected(tmp_path, mode):
    path = private_config(tmp_path, "")
    path.chmod(mode)
    with pytest.raises(ValueError, match="private"):
        Config.load(path)


def test_readonly_private_config_is_allowed(tmp_path):
    path = private_config(tmp_path, _AUTHORITY)
    path.chmod(0o400)
    Config.load(path).require_live()


def test_symlinks_hardlinks_and_special_files_are_rejected(tmp_path):
    target = private_config(tmp_path, _AUTHORITY)
    link = tmp_path / "link.toml"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        Config.load(link)
    link.unlink()
    link.symlink_to(tmp_path / "missing.toml")
    with pytest.raises(ValueError):
        Config.load(link)
    link.unlink()
    os.link(target, link)
    with pytest.raises(ValueError, match="private"):
        Config.load(link)
    fifo = tmp_path / "fifo.toml"
    os.mkfifo(fifo, 0o600)
    with pytest.raises(ValueError, match="regular file"):
        Config.load(fifo)
    with pytest.raises(ValueError):
        Config.load(tmp_path)


def test_unowned_config_directory_is_rejected(tmp_path, monkeypatch):
    path = private_config(tmp_path, _AUTHORITY)
    uid = os.getuid()
    monkeypatch.setattr(lob_config.os, "getuid", lambda: uid + 1)
    with pytest.raises(ValueError, match="owned"):
        Config.load(path)


def test_writable_or_symlinked_config_directory_is_rejected(tmp_path):
    directory = tmp_path / "private"
    directory.mkdir(mode=0o700)
    path = private_config(directory, _AUTHORITY)
    alias = tmp_path / "alias"
    alias.symlink_to(directory, target_is_directory=True)
    with pytest.raises(ValueError):
        Config.load(alias / "config.toml")
    directory.chmod(0o777)
    with pytest.raises(ValueError, match="directory"):
        Config.load(path)


def test_config_is_independent_of_working_directory(tmp_path, monkeypatch):
    path = private_config(tmp_path, _AUTHORITY)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    Config.load(path).require_live()
    with pytest.raises(ValueError, match="absolute"):
        Config.load(Path("config.toml"))


@pytest.mark.parametrize(
    ("browser", "expected"),
    [
        ("default", ["/usr/bin/open"]),
        ("Safari", ["/usr/bin/open", "-a", "Safari"]),
        ("Google Chrome", ["/usr/bin/open", "-a", "Google Chrome"]),
        (
            "chrome-private",
            [
                "/usr/bin/open",
                "-na",
                "Google Chrome",
                "--args",
                "--incognito",
                "--new-window",
            ],
        ),
    ],
)
def test_browser_uses_argument_vectors_without_shell(monkeypatch, browser, expected):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(lob_config.subprocess, "run", run)
    url = display_url("replay", 8026)
    open_browser(browser, url)
    assert calls == [
        (
            expected + [url],
            {
                "check": False,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            },
        )
    ]


def test_no_browser_and_invalid_targets_do_not_launch(monkeypatch):
    def run(*args, **kwargs):
        pytest.fail("browser must not launch")

    monkeypatch.setattr(lob_config.subprocess, "run", run)
    open_browser("none", display_url("live", 8028))
    for url in (
        "https://example.com/",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://127.0.0.1:80/",
        "http://127.0.0.1:8028/?command=secret",
        "http://127.0.0.1:8028/@example.com",
        "http://127.0.0.1:8028/\n",
    ):
        with pytest.raises(ValueError):
            open_browser("default", url)
    with pytest.raises(ValueError):
        open_browser("Safari; touch /tmp/no", display_url("live", 8028))


def test_browser_failure_is_oserror_for_link_fallback(monkeypatch):
    monkeypatch.setattr(
        lob_config.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1),
    )
    with pytest.raises(OSError, match="local display link"):
        open_browser("default", display_url("live", 8028))


@pytest.mark.parametrize("port", [True, 1023, 65536, "8028"])
def test_display_url_rejects_invalid_ports(port):
    with pytest.raises(ValueError, match="port"):
        display_url("live", port)


@pytest.mark.parametrize("mode", ["LIVE", "authored", ""])
def test_unknown_mode_cannot_default_to_live(mode):
    with pytest.raises(ValueError, match="mode"):
        Config().display_args(mode)
    with pytest.raises(ValueError, match="mode"):
        display_url(mode, 8028)
