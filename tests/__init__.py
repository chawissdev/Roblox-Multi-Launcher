"""Test package. The app's folder-permission check would open a modal warning about the real
project folder (BASE_DIR) a moment after any test builds the app, so it is off for all tests;
tests/test_folder_acl.py turns it on where it tests it."""

from app.ui.controllers import tools as _tools

_tools.FOLDER_ACCESS_STARTUP_CHECK = False
