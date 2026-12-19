import unittest
from unittest.mock import patch, Mock
from datetime import datetime, timezone
import closes, schedule_guard as guard

class Backup(unittest.TestCase):
    def test_slots(self):
        for h, m in [(21,17),(22,13),(23,21)]:
            t=datetime(2026,12,18,h,m,tzinfo=timezone.utc)
            cron=f"{m} {h} * * 5"
            self.assertEqual(guard.target(t,t,'schedule',None,cron),'2026-12-18')
            with self.assertRaises(ValueError):
                guard.target(t.replace(minute=m-1),t,'schedule',None,cron)
    def test_sina(self):
        body='var_data=([{"d":"2026-12-17","c":"2.00"},{"d":"2026-12-18","c":"3.01"}]);'
        with patch.object(closes,'get',return_value=Mock(text=body)):
            r=closes.read('NDX','Sina','2026-12-17','2026-12-18')
            self.assertEqual(r['value'],3.01)
            with self.assertRaises(KeyError):
                closes.read('NDX','Sina','2026-12-18','2026-12-19')
        view=closes.public_checks({'NDX':{'Sina':r,'Nasdaq':{'error':'timeout'},'Yahoo':dict(r,provider='Yahoo')}},'2026-12-18')
        self.assertTrue(view['NDX']['matched'])
        self.assertNotIn('3.01',str(view))
