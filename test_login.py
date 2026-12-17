"""Exercise the user-controlled startup toggle without changing the Windows registry."""
from unittest.mock import MagicMock, patch
import unittest
import sys
import winreg
import phone

class LoginTest(unittest.TestCase):
    def test_optional_and_scoped(self):
        reg=MagicMock()
        reg.KEY_QUERY_VALUE=winreg.KEY_QUERY_VALUE
        reg.KEY_SET_VALUE=winreg.KEY_SET_VALUE
        key=reg.OpenKey.return_value.__enter__.return_value
        with patch.dict(sys.modules,{"winreg":reg}),patch.object(sys,"frozen",True,create=True):
            reg.QueryValueEx.side_effect=FileNotFoundError
            self.assertFalse(phone.login_launch())
            reg.SetValueEx.assert_not_called()
            self.assertTrue(phone.login_launch(True))
            value=f'"{sys.executable}" --login'
            reg.SetValueEx.assert_called_once_with(key,phone.RUN_NAME,0,reg.REG_SZ,value)
            reg.QueryValueEx.side_effect=None
            reg.QueryValueEx.return_value=("different program",1)
            with self.assertRaises(OSError):
                phone.login_launch(False)
            reg.DeleteValue.assert_not_called()
            reg.QueryValueEx.return_value=(value,1)
            self.assertTrue(phone.login_launch())
            self.assertFalse(phone.login_launch(False))
            reg.DeleteValue.assert_called_once_with(key,phone.RUN_NAME)
