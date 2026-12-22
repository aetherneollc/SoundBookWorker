from offline_preview import TOWN,CITY,routes,vista
import pytest

@pytest.mark.parametrize("sid,count",[(TOWN,28),(CITY,12)])
def test_vistas(sid,count):
    assert len(list(routes(sid,0)))==count
    assert list(routes(sid,0))!=list(routes(sid,1))
    frame=vista(sid,0)
    assert frame.size==(640,360)
    assert frame.tobytes()!=vista(sid,1).tobytes()
