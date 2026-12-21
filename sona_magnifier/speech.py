"""Speaking through Speech Dispatcher, on its own, apart from any screen
reader. Uses the voices Speech Dispatcher has (OpenEVV, RHVoice, eSpeak NG
and so on).

For tests, SONA_MAGNIFIER_SPEECH_LOG=FILE writes what would be said to
FILE instead, and nothing is spoken.
"""

import os
import threading
import time

from gi.repository import GLib


class Speaker:
    def __init__(self, settings):
        self.settings = settings
        self.client = None
        self.speaking = False
        self.log_path = os.environ.get("SONA_MAGNIFIER_SPEECH_LOG")
        self.lock = threading.Lock()
        self.error = None

    # ----- connection -----

    def _connect(self):
        if self.client is not None:
            return self.client
        try:
            import speechd
            client = speechd.Client("sona-magnifier", component="magnifier")
        except Exception as exc:       # no Speech Dispatcher, or it failed
            self.error = str(exc)
            return None
        self.client = client
        self.error = None
        self.apply_voice()
        return client

    def _drop(self):
        try:
            if self.client is not None:
                self.client.close()
        except Exception:
            pass
        self.client = None

    def apply_voice(self):
        """Use the engine, voice, rate, pitch and volume from the settings."""
        if self.log_path:
            return
        c = self.client
        if c is None:
            return
        s = self.settings
        try:
            if s["speech_module"]:
                c.set_output_module(s["speech_module"])
            if s["speech_voice"]:
                c.set_synthesis_voice(s["speech_voice"])
            c.set_rate(int(s["speech_rate"]))
            c.set_pitch(int(s["speech_pitch"]))
            c.set_volume(int(s["speech_volume"]))
        except Exception as exc:
            self.error = str(exc)
            self._drop()

    # ----- what there is -----

    def modules(self):
        if self.log_path:
            return ["test-engine"]
        c = self._connect()
        if c is None:
            return []
        try:
            return list(c.list_output_modules())
        except Exception:
            self._drop()
            return []

    def voices(self, module=None):
        """[(name, language, variant)] for an engine."""
        if self.log_path:
            return [("Test voice", "en", "none")]
        c = self._connect()
        if c is None:
            return []
        try:
            if module:
                c.set_output_module(module)
            voices = list(c.list_synthesis_voices())
            self.apply_voice()      # back to the chosen engine
            return voices
        except Exception:
            self._drop()
            return []

    # ----- speaking -----

    def say(self, text, priority="text"):
        text = (text or "").strip()
        if not text:
            return False
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write("%.3f %s: %s\n" % (time.time(), priority, text))
            if priority == "text":
                self.speaking = True
            return True
        for attempt in range(2):
            c = self._connect()
            if c is None:
                return False
            try:
                c.set_priority(priority)
                if priority == "text":
                    # Only reading text counts as "speaking": the key that
                    # reads highlighted text stops it when pressed again.
                    self.speaking = True
                    c.speak(text, callback=self._callback,
                            event_types=(_cb("END"), _cb("CANCEL")))
                else:
                    c.speak(text)
                return True
            except Exception as exc:
                self.error = str(exc)
                self.speaking = False
                self._drop()        # try again once with a new connection
        return False

    def announce(self, text):
        """A short message about a change ("Zoom 3 times")."""
        if self.settings["speak_changes"]:
            self.say(text, priority="message")

    def stop(self):
        self.speaking = False
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write("%.3f stop\n" % time.time())
            return
        if self.client is not None:
            try:
                self.client.cancel()
            except Exception:
                self._drop()

    def _callback(self, event_type, *args):
        # Called from Speech Dispatcher's own thread.
        GLib.idle_add(self._finished)

    def _finished(self):
        self.speaking = False
        return False

    def close(self):
        self._drop()


def _cb(name):
    import speechd
    return getattr(speechd.CallbackType, name)
