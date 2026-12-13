"""Local unit checks of managed stack setup; never invokes systemd or Nginx."""
import os
import time
import unittest
from unittest.mock import patch
from managed_stack import child_env, require_context, BACK
from lab_core import elapsed_clock

class ManagedStackTests(unittest.TestCase):
    def env(self):
        return {'MAS_LAB_MODE':'local','MAS_LAB_BUILD':'a'*32,'MAS_LAB_EXPIRES_UNIX':str(int(time.time())+60),'MAS_LAB_LEASE_END_NS':str(int((elapsed_clock()+50)*1e9)), 'SECRET':'synthetic'}
    def test_child_environment(self):
        source=self.env(); env=child_env(source)
        self.assertNotIn('SECRET',env); self.assertEqual(env['MAS_LAB_HOST'],f'127.0.0.1:{BACK}')
        self.assertEqual(env['MAS_LAB_LEASE_END_NS'],source['MAS_LAB_LEASE_END_NS'])
    def test_no_public_mode(self):
        with self.assertRaises(ValueError):child_env(dict(self.env(),MAS_LAB_MODE='public'))
    def test_no_missing_lease(self):
        with self.assertRaises(ValueError):child_env(dict(self.env(),MAS_LAB_LEASE_END_NS=''))
    def test_root_refused(self):
        with patch('managed_stack.os.geteuid',return_value=0):
            with self.assertRaises(RuntimeError):require_context()
    def test_non_systemd_refused(self):
        with patch('managed_stack.os.geteuid',return_value=1000),patch('managed_stack.Path.read_text',return_value='not-systemd'):
            with self.assertRaisesRegex(RuntimeError,'SYSTEMD_REQUIRED'):require_context()
    def test_unmanaged_unit_refused(self):
        with patch('managed_stack.os.geteuid',return_value=1000),patch('managed_stack.Path.read_text',side_effect=['systemd','0::/wrong.service']):
            with self.assertRaisesRegex(RuntimeError,'UNIT_REQUIRED'):require_context()
    def test_external_network_refused(self):
        with patch('managed_stack.os.geteuid',return_value=1000),patch('managed_stack.Path.read_text',side_effect=['systemd','0::/system.slice/mas-rc3-stack.service']),patch('managed_stack.socket.if_nameindex',return_value=[(1,'lo'),(2,'eth0')]):
            with self.assertRaisesRegex(RuntimeError,'PRIVATE_NETWORK_REQUIRED'):require_context()
