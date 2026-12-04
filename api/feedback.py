import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.web import BaseHandler  # noqa: E402


class handler(BaseHandler):
    route = "feedback"
