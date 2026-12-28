import time

import pytest
from openpyxl import Workbook

from data_mask.config import Config
from data_mask.vault import Vault
from data_mask.xlsxmask import mask_xlsx


@pytest.mark.slow
def test_50k_rows_under_60s(tmp_path):
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("S")
    ws.append(["이름", "연락처", "이메일", "주소", "상태", "금액", "서버", "비고"])
    for i in range(50_000):
        ws.append([f"사용자{i % 20000}", f"010-{i % 9000 + 1000}-{i % 10000:04d}", f"user{i % 20000}@example.com",
                   f"서울시 강남구 {i % 5000}", "미납" if i % 3 else "완납", i * 10, f"host-{i % 300}.corp.example",
                   f"문의 {i}"])
    src = tmp_path / "big.xlsx"
    wb.save(src)
    started = time.monotonic()
    with Vault(tmp_path / "v.db") as vault:
        report = mask_xlsx(src, tmp_path / "m.xlsx", vault, Config.default())
    elapsed = time.monotonic() - started
    print(f"elapsed {elapsed:.1f}s, counts {dict(report.counts)}")
    assert elapsed < 60
