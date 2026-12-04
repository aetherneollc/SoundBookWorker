from director_audit import audit


def test_audit_flags_repeated_empty_hold():
    stage = {'fps': 24, 'total_frames': 624, 'shots': [
        {'id': 'A', 'start_frame': 0, 'end_frame': 312, 'camera': {'landscape': {'zoom': 1, 'x': 0, 'y': 0}}, 'actors': [], 'props': [], 'events': []},
        {'id': 'B', 'start_frame': 312, 'end_frame': 624, 'camera': {'landscape': {'zoom': 1, 'x': 0, 'y': 0}}, 'actors': [{'id': 'lin'}], 'props': [], 'events': []},
    ]}
    report = audit(stage)
    assert report['shots'] == 2
    assert report['unique_landscape_cameras'] == 1
    assert {(x['shot'], x['code']) for x in report['issues']} == {
        ('A', 'long_hold'), ('A', 'empty_beat'), ('B', 'long_hold'), ('B', 'same_camera_consecutive')}
