import os
import time
import unittest
from unittest.mock import patch

from app import access


class EpisodeAccessTest(unittest.TestCase):
    def setUp(self):
        access._cache.clear()
        self.addCleanup(access._cache.clear)

    def test_owner_only_by_default(self):
        with patch.dict(os.environ, {"ALL_EPISODES_USER_EMAILS": ""}):
            self.assertTrue(access.can_access_episode(3, 3))
            self.assertFalse(access.can_access_episode(3, 7))
            self.assertFalse(access.can_access_episode(None, 7))
            self.assertTrue(access.can_access_episode(3, None))
            self.assertEqual(access.studio_owner_id(7), 7)

    def test_listed_user_sees_every_episode(self):
        access._cache[7] = (time.time(), True)
        access._cache[8] = (time.time(), False)
        with patch.dict(os.environ, {"ALL_EPISODES_USER_EMAILS": "all@example.com"}):
            self.assertTrue(access.can_access_episode(3, 7))
            self.assertFalse(access.can_access_episode(3, 8))
