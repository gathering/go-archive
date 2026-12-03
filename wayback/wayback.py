"""pywb's own entry point (pywb/apps/wayback.py), with one change: pywb's
servers inside the process, which it asks for every capture it replays, log no
requests. They used gevent's default, a line on stderr for each, and pywb has
no setting for it. Errors are still logged.
"""

from gevent.monkey import patch_all; patch_all()  # noqa: E702, as pywb does it

import gevent.pywsgi
import pywb.utils.geventserver


class QuietWSGIServer(gevent.pywsgi.WSGIServer):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("log", None)
        super().__init__(*args, **kwargs)


pywb.utils.geventserver.WSGIServer = QuietWSGIServer

from pywb.apps.frontendapp import FrontEndApp  # noqa: E402

application = FrontEndApp()
