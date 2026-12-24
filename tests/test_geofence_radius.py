# -*- coding: utf-8 -*-
"""نطاق البصمة من الموبايل: لحد 250 كم (الكويت كلها)، بعد ما كان 5000 متر."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from test_security_blockers import web  # noqa: F401,E402


def test_clamp_allows_all_of_kuwait():
    from utils.settings_utils import clamp_geofence_radius, GEOFENCE_MAX_METERS
    assert GEOFENCE_MAX_METERS == 250000
    assert clamp_geofence_radius('200000') == 200000
    assert clamp_geofence_radius(999999) == 250000
    assert clamp_geofence_radius(5) == 20
    assert clamp_geofence_radius('x') == 150


def test_branch_saves_a_radius_above_5000(web):
    c, con, A, admin = web
    c.post('/branches/save', data={'name': 'فرع الكويت', 'latitude': '29.3759', 'longitude': '47.9774',
                                   'geofence_radius': '200000', 'is_active': '1'})
    r = con.execute("SELECT geofence_radius FROM branches WHERE name = 'فرع الكويت'").fetchone()
    assert r and r[0] == 200000

