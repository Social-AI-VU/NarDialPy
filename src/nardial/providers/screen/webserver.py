"""Configuration of the SIC webserver that serves NarDialPy's screen and a project's own assets.

``run-webserver`` runs in its own process, so it only knows what is in the ``WebserverConf`` it
receives. ``screen_webserver_conf()`` puts the assets folder in there, and lets the webserver load
``AssetsExtension``, which serves that folder at ``/assets/``.
"""

from __future__ import annotations

from pathlib import Path

_WEB_DIR = Path(__file__).parent / "web"


def screen_webserver_conf(assets_root: str | Path | None = None, port: int = 5000, **kwargs):
    """Create the SIC ``WebserverConf`` for NarDialPy's screen.

    Parameters
    ----------
    assets_root : str or Path, optional
        Folder with the project's images and videos. Dialogs refer to its files as
        ``assets/<path in this folder>``. Everything in it can be opened by anyone who can reach
        the webserver.
    port : int
        Port the webserver listens on.
    **kwargs
        Other ``WebserverConf`` options, e.g. ``cors_allowed_origins``.

    Raises
    ------
    NotADirectoryError
        If ``assets_root`` is not an existing folder.
    """
    from sic_framework.services.webserver.webserver_service import WebserverConf

    kwargs.setdefault("templates_dir", str(_WEB_DIR / "templates"))
    kwargs.setdefault("static_dir", str(_WEB_DIR / "static"))
    if assets_root is None:
        return WebserverConf(port=port, **kwargs)

    assets_dir = Path(assets_root).resolve()
    if not assets_dir.is_dir():
        raise NotADirectoryError(f"Assets folder does not exist: {assets_dir}")
    kwargs["extensions"] = [*(kwargs.get("extensions") or []), f"{__name__}:AssetsExtension"]
    conf = WebserverConf(port=port, **kwargs)
    conf.nardial_assets_dir = str(assets_dir)  # read by AssetsExtension in the webserver process
    return conf


class AssetsExtension:
    """SIC webserver extension that serves the assets folder at ``/assets/<path>``."""

    def __init__(self, component):
        self._assets_dir = component.params.nardial_assets_dir
        self._logger = component.logger

    def register_routes(self, app) -> None:
        from flask import send_from_directory
        from werkzeug.exceptions import NotFound

        @app.route("/assets/<path:filename>")
        def nardial_assets(filename):
            try:
                return send_from_directory(self._assets_dir, filename)
            except NotFound:
                self._logger.warning(f"Asset not found: {filename} (in {self._assets_dir})")
                raise
