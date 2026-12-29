"""
Screen Provider Demo
====================

Demonstrates the NarDialPy screen provider: transcript display, images, iframes,
HTML snippets, and interactive buttons — all driven from a dialog JSON file.

No cloud services are required: Pepper speaks the lines with its built-in voice
(NaoqiTTSProvider) and NLU input is read from the keyboard (WrittenKeywordNLUProvider).

Setup
-----
1. Install the webserver extra (Flask + Flask-SocketIO):

       pip install "nardial[webserver]"

2. Start Redis in a separate terminal. Pepper must be able to reach it, so it accepts connections
   from the network. Choose your own password first, see "Using a robot" in the README. This demo
   does not load conf/.env, so also set DB_PASS in the terminals of steps 3 and 4:

       # Windows
       conf/redis/redis-server.exe conf/redis/redis.conf --bind 0.0.0.0

       # macOS / Linux
       redis-server conf/redis/redis.conf --bind 0.0.0.0

3. Start the SIC webserver in another separate terminal:

       run-webserver

4. Run this script:

       python examples/demo_pepper_tablet.py

5. Open your browser to:

       http://localhost:5000

The browser window shows the screen output. The terminal shows the transcript and
prompts you for keyboard input when the dialog asks a question.
"""

import sys
from pathlib import Path

from sic_framework.devices.pepper import Pepper
from sic_framework.services.webserver.webserver_service import Webserver

from nardial.providers.device.pepper import PepperAdapter
from nardial.providers.tts.naoqi import NaoqiTTSProvider
from nardial.providers.nlu.written_keyword import WrittenKeywordNLUProvider
from nardial.providers.screen.pepper_tablet import PepperTabletScreenAdapter
from nardial.providers.screen.webserver import screen_webserver_conf
from nardial.conversation_agent import ConversationAgent
from nardial.session_manager import SessionManager

# Images and videos: "assets/images/apple.jpg" in the dialog JSON is images/apple.jpg in this folder.
assets_root = Path(__file__).parent / "assets"

if __name__ == "__main__":
    # ── Device ────────────────────────────────────────────────────────────────
    pepper = Pepper("10.0.0.148")
    device = PepperAdapter(pepper)

    # ── Screen provider ────────────────────────────────────────────────────────
    # The host IP is your computer's LAN address that Pepper can route to (not localhost)
    # You can find it with `ipconfig` (Windows) or `ifconfig` (macOS/Linux) in the terminal.
    host_ip = "10.0.0.184"
    port = 5000

    # The SIC Webserver must be running (run-webserver) before this line.
    # screen_webserver_conf() tells it to serve the NarDialPy screen frontend bundled
    # with the package, and the assets folder that the dialog JSON refers to.
    # CORS is configured to allow the Pepper tablet to access the webserver, but
    # you may need to adjust the allowed origin IP address depending on your network setup.
    allowed_origin = f"http://{host_ip}:{port}"
    webserver = Webserver(
        conf=screen_webserver_conf(
            assets_root=assets_root,
            port=port,
            cors_allowed_origins=[allowed_origin],
        )
    )

    screen = PepperTabletScreenAdapter(
        webserver=webserver,
        host_ip=host_ip,
        tablet=pepper.tablet,
        port=port,
    )

    # ── Agent ──────────────────────────────────────────────────────────────────
    agent = ConversationAgent(
        device=device,
        tts_provider=NaoqiTTSProvider(device=device, language="English"),
        nlu_provider=WrittenKeywordNLUProvider(),
        screen_provider=screen,
    )

    # ── Session ────────────────────────────────────────────────────────────────
    manager = SessionManager(
        session_agenda=["screen_demo"],
        agent=agent,
        dialog_json_path=str(Path(__file__).parent / "dialog_json" / "demo_pepper_tablet.json"),
        participant_id="screen_demo_user",
    )
    manager.run()

    sys.exit()