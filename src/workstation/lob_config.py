"""Private, bounded preferences for the display-only macOS launcher."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import stat
import subprocess
import tomllib


DEFAULT_CONFIG_PATH = Path.home() / ".config" / "lob" / "config.toml"
_VENUES = ("hyperliquid", "coinbase", "kraken", "gemini")
_KEYS = frozenset(
    (
        "workspace",
        "port",
        "replay_port",
        "duration_seconds",
        "venues",
        "primary",
        "browser",
        "watchlists",
        "confirm_personal_display",
    )
)
_MAX_FILE_BYTES = 65536
_MAX_WATCHLISTS = 16


def _port(value: object) -> bool:
    return type(value) is int and 1024 <= value <= 65535


def _identity_text(value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 256
        and value.isascii()
        and all("!" <= char <= "~" for char in value)
    )


def _browser_name(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._()-]{0,63}", value) is not None
        and value == value.strip()
    )


def _read_private(path: Path) -> bytes | None:
    path = path.expanduser()
    if not path.is_absolute():
        raise ValueError("config path must be absolute")
    try:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("cannot safely open config directory") from None
    try:
        metadata = os.fstat(directory)
        if metadata.st_uid != os.getuid() or metadata.st_mode & 0o022:
            raise ValueError(
                "config directory must be owned by you and not publicly writable"
            )
        try:
            descriptor = os.open(
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
        except FileNotFoundError:
            return None
        except OSError:
            raise ValueError("cannot safely open config file") from None
        with os.fdopen(descriptor, "rb") as handle:
            metadata = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != os.getuid()
                or metadata.st_nlink != 1
                or stat.S_IMODE(metadata.st_mode) not in (0o400, 0o600)
            ):
                raise ValueError(
                    "config must be a private, owned regular file (mode 600 or 400)"
                )
            if metadata.st_size > _MAX_FILE_BYTES:
                raise ValueError("config file exceeds 64 KiB")
            content = handle.read(_MAX_FILE_BYTES + 1)
            if len(content) > _MAX_FILE_BYTES:
                raise ValueError("config file exceeds 64 KiB")
            return content
    except OSError:
        raise ValueError("cannot safely read config file") from None
    finally:
        os.close(directory)


@dataclass(frozen=True)
class Config:
    workspace: str = "live"
    port: int = 8028
    replay_port: int = 8026
    duration_seconds: int = 3600
    venues: tuple[str, ...] = _VENUES
    primary: str = "hyperliquid:info:perpetual:BTC"
    browser: str = "default"
    watchlists: dict[str, tuple[str, ...]] = field(default_factory=dict)
    confirm_personal_display: bool = False
    _explicit_venues: bool = field(default=False, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.workspace, str) or self.workspace not in (
            "live",
            "replay",
        ):
            raise ValueError("workspace must be live or replay")
        if not _port(self.port) or not _port(self.replay_port):
            raise ValueError("ports must be integers in 1024..65535")
        if self.port == self.replay_port:
            raise ValueError("live and replay ports must be distinct")
        if (
            type(self.duration_seconds) is not int
            or not 1 <= self.duration_seconds <= 28800
        ):
            raise ValueError("duration_seconds must be an integer in 1..28800")
        if (
            not isinstance(self.venues, tuple)
            or not 1 <= len(self.venues) <= len(_VENUES)
            or any(
                not isinstance(venue, str) or venue not in _VENUES
                for venue in self.venues
            )
            or len(set(self.venues)) != len(self.venues)
        ):
            raise ValueError("venues must explicitly name distinct admitted venues")
        if not _identity_text(self.primary):
            raise ValueError("primary must be a bounded exact instrument ID")
        if not _browser_name(self.browser):
            raise ValueError(
                "browser must be default, chrome-private, none, or an app name"
            )
        if type(self.confirm_personal_display) is not bool:
            raise ValueError("confirm_personal_display must be boolean")
        if (
            not isinstance(self.watchlists, dict)
            or len(self.watchlists) > _MAX_WATCHLISTS
        ):
            raise ValueError("watchlists must be a table with at most 16 named sets")
        for name, identities in self.watchlists.items():
            if (
                not isinstance(name, str)
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", name) is None
            ):
                raise ValueError(
                    "watchlist names must be 1..32 ASCII letters, digits, "
                    "hyphens or underscores"
                )
            if (
                not isinstance(identities, tuple)
                or not 1 <= len(identities) <= 48
                or any(not _identity_text(identity) for identity in identities)
                or len(set(identities)) != len(identities)
            ):
                raise ValueError(
                    "each watchlist must contain 1..48 distinct exact instrument IDs"
                )

    @classmethod
    def load(cls, path: Path) -> "Config":
        content = _read_private(path)
        if content is None:
            return cls()
        try:
            values = tomllib.loads(content.decode("utf-8"))
        except (UnicodeError, tomllib.TOMLDecodeError):
            raise ValueError("config must contain valid UTF-8 TOML") from None
        if values.keys() - _KEYS:
            raise ValueError("config contains unsupported keys")
        explicit_venues = "venues" in values
        if values.get("confirm_personal_display") is True and not explicit_venues:
            raise ValueError(
                "personal display confirmation requires explicitly named venues "
                "in ~/.config/lob/config.toml"
            )
        if explicit_venues:
            if not isinstance(values["venues"], list):
                raise ValueError("venues must be an array of admitted venue names")
            values["venues"] = tuple(values["venues"])
        if "watchlists" in values:
            watchlists = values["watchlists"]
            if not isinstance(watchlists, dict):
                raise ValueError(
                    "watchlists must be a table of exact instrument ID arrays"
                )
            for name, identities in watchlists.items():
                if not isinstance(identities, list):
                    raise ValueError(
                        "watchlists must contain arrays of exact instrument IDs"
                    )
                watchlists[name] = tuple(identities)
        config = cls(**values)
        object.__setattr__(config, "_explicit_venues", explicit_venues)
        return config

    def require_live(self) -> None:
        if not self.confirm_personal_display or not self._explicit_venues:
            raise ValueError(
                "live display requires personal display confirmation "
                "and explicitly named venues in ~/.config/lob/config.toml"
            )
        # Keep server/adapter imports out of configuration, help, status and replay.
        from .display_profile import _native_identity

        try:
            _native_identity(self.primary, self.venues)
            for identities in self.watchlists.values():
                for identity in identities:
                    _native_identity(identity, self.venues)
        except ValueError:
            raise ValueError(
                "primary and watchlists must use exact native IDs from the named venues"
            ) from None

    def display_args(self, mode: str) -> list[str]:
        if mode == "replay":
            return ["display", "--authored", "--port", str(self.replay_port)]
        if mode != "live":
            raise ValueError("mode must be live or replay")
        self.require_live()
        args = ["display"]
        for venue in self.venues:
            args.extend(("--authorized-venue", venue))
        args.extend(
            (
                "--primary",
                self.primary,
                "--confirm-personal-display",
                "--duration-seconds",
                str(self.duration_seconds),
                "--port",
                str(self.port),
            )
        )
        return args


def display_url(mode: str, port: int) -> str:
    """Build a URL using the active service's port, not saved preferences."""
    if mode not in ("live", "replay"):
        raise ValueError("mode must be live or replay")
    if not _port(port):
        raise ValueError("port must be an integer in 1024..65535")
    suffix = "?study=reservoir" if mode == "replay" else ""
    return f"http://127.0.0.1:{port}/{suffix}"


def open_browser(browser: str, url: str) -> None:
    """Open only a launcher loopback URL, never a command or remote target."""
    if not _browser_name(browser):
        raise ValueError(
            "browser must be default, chrome-private, none, or an app name"
        )
    match = re.fullmatch(
        r"http://127\.0\.0\.1:([0-9]{1,5})/(?:\?study=reservoir)?", url
    )
    if match is None or not _port(int(match[1])):
        raise ValueError("browser URL must be a local display or replay URL")
    if browser == "none":
        return
    args = ["/usr/bin/open"]
    if browser == "chrome-private":
        args.extend(("-na", "Google Chrome", "--args", "--incognito", "--new-window"))
    elif browser != "default":
        args.extend(("-a", browser))
    args.append(url)
    result = subprocess.run(
        args,
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        raise OSError("browser could not be opened; use the local display link")
