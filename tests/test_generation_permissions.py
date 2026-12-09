"""Published PDF generations must inherit the library ACL on Windows."""
import ctypes
from ctypes import wintypes
import json
import os

import fitz
import pytest

from app.ingest import import_documents


def dacl_is_protected(path):
    security = ctypes.WinDLL('advapi32', use_last_error=True)
    security.GetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID,
                                        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    security.GetFileSecurityW.restype = wintypes.BOOL
    security.GetSecurityDescriptorControl.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.WORD),
                                                      ctypes.POINTER(wintypes.DWORD)]
    security.GetSecurityDescriptorControl.restype = wintypes.BOOL
    needed = wintypes.DWORD()
    security.GetFileSecurityW(str(path), 4, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise ctypes.WinError(ctypes.get_last_error())
    descriptor = ctypes.create_string_buffer(needed.value)
    if not security.GetFileSecurityW(str(path), 4, descriptor, needed, ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    control, revision = wintypes.WORD(), wintypes.DWORD()
    if not security.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(control.value & 0x1000)  # SE_DACL_PROTECTED disables inheritance.


@pytest.mark.skipif(os.name != 'nt', reason='Windows ACL inheritance regression')
def test_published_generation_keeps_parent_acl_inheritance(tmp_path):
    inbox, library = tmp_path/'inbox', tmp_path/'library'
    inbox.mkdir()
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((50, 70), 'A real PDF fixture describing local document search and source citations.')
        pdf.save(inbox/'manual.pdf')
    import_documents(inbox, library)
    manifest = json.loads((library/'manifest.json').read_text(encoding='utf-8'))
    generation = (library/manifest['documents'][0]['path']).parent
    assert not dacl_is_protected(generation)
    assert all(not dacl_is_protected(p) for p in generation.iterdir())
