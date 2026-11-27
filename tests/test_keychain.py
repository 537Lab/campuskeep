"""Native credential checks use synthetic function stubs, never the real Keychain."""
import ctypes
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import keychain_setup as keychain

class KeychainTests(unittest.TestCase):
    def identity(self):
        return SimpleNamespace(pw_name='example',pw_dir='/Users/example')

    def test_account_uses_process_owner_despite_inherited_shell_identity(self):
        with patch.object(keychain,'local_identity',self.identity), patch.dict(os.environ,{'USER':'other','LOGNAME':'root'}):
            self.assertEqual(keychain.account_name(),'example')

    def test_presence_check_never_requests_password_or_length(self):
        calls=[]
        def find(*args):
            calls.append(args)
            return 0
        lib=SimpleNamespace(SecKeychainFindGenericPassword=find)
        with patch.object(keychain,'local_identity',self.identity), patch.dict(os.environ,{'HOME':'/Users/example'}), patch.object(keychain.ctypes,'CDLL',return_value=lib):
            result=keychain.inspect_credential()
        self.assertEqual(result['status'],'present')
        self.assertEqual(result['account'],'example')
        self.assertEqual(calls[0][5:],(None,None,None))
        self.assertEqual(calls[0][4],b'example')

    def test_changed_home_opens_owner_login_keychain_without_changing_search_list(self):
        paths=[];released=[]
        def opened(path,out):
            paths.append(path)
            ctypes.cast(out,ctypes.POINTER(ctypes.c_void_p))[0]=99
            return 0
        def find(*args):
            self.assertEqual(args[0].value,99)
            self.assertEqual(args[5:],(None,None,None))
            return -25300
        def release(ref):released.append(ref.value)
        lib=SimpleNamespace(SecKeychainOpen=opened,SecKeychainFindGenericPassword=find,CFRelease=release)
        with patch.object(keychain,'local_identity',self.identity), patch.dict(os.environ,{'HOME':'/tmp/obsolete-home'}), patch.object(keychain.ctypes,'CDLL',return_value=lib):
            self.assertEqual(keychain.inspect_credential()['status'],'missing')
        self.assertEqual(paths,[b'/Users/example/Library/Keychains/login.keychain-db'])
        self.assertEqual(released,[99])
