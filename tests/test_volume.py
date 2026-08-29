from ashare_pulse.analysis.volume import classify_volume


def test_volume_thresholds() -> None:
    assert classify_volume(None) == "无数据"
    assert classify_volume(0.79) == "缩量"
    assert classify_volume(0.8) == "正常"
    assert classify_volume(1.2) == "正常"
    assert classify_volume(1.21) == "放量"
