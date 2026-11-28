from datetime import date

from app.modules.lifecycle.parsing import parse_rtr_description
from app.modules.lifecycle.settings import LifecycleSettings

S = LifecycleSettings()

PROMOTION = """Vui lòng mô tả yêu cầu:

Loại biến động: Thăng chức



A. Thông tin nhân viên

1. Họ & tên: Bùi Thị Thùy Trang

2. Mã nhân viên: 003237

3. Ngày hiệu lực: 06/10/2026

4. Chức danh nội bộ: Chuyên Viên Cấp cao Phân Tích Ngành Bất Động Sản (Senior Research Analyst, Property Sector)

5. Chức danh bên ngoài: Chuyên Viên Cấp cao Phân Tích Ngành Bất Động Sản (Senior Research Analyst, Property Sector)

6. Khối: Nghiên Cứu

7. Phòng: Nghiên Cứu Cổ Phiếu

8. Bộ phận: Nghiên Cứu Ngành Bất Động Sản

9. Nơi làm việc: Trụ Sở Chính

10. Số điện thoại: 0978209210

11. Quản lý trực tiếp: Hồ Thị Kiều Trang (002500)

12. Quản lý gián tiếp: Redhead Peter



B. Thiết lập HR

1. Nhân viên môi giới: Không

4. Ghi chú: Thay đổi chức danh mới



C. Thiết lập GRC

1. GRC cần cập nhật thông tin?: null
"""

TITLE_CHANGE = """Vui lòng mô tả yêu cầu:

Loại biến động: Thay đổi chức danh



A. Thông tin nhân viên

1. Họ & tên: Trần Thị Thành

2. Mã nhân viên: 000076

3. Ngày hiệu lực: 01/10/2026

4. Chức danh nội bộ: Giám Đốc Cấp Cao Quy Định & Quy trình (Senior Director, Head of Legal & Regulatory Process)

5. Chức danh bên ngoài: Giám Đốc Cấp Cao – Khối Tài Chính Doanh Nghiệp (Senior Director – Corporate Finance Division)

6. Khối: Tài Chính Doanh Nghiệp

7. Phòng: Quy Định & Quy Trình

8. Bộ phận: null

9. Nơi làm việc: Trụ Sở Chính

10. Số điện thoại: 090 966 4382

11. Quản lý trực tiếp: Pham Ngoc Bich (001757)

12. Quản lý gián tiếp: Trịnh Hoài Giang



B. Thiết lập HR

1. Nhân viên môi giới: Không

4. Ghi chú: Thay đổi chức danh bên ngoài
VIET: Giám Đốc Cấp Cao - Khối Tài Chính Doanh Nghiệp
EN: Senior Director - Corporate Finance Division



C. Thiết lập GRC

1. GRC cần cập nhật thông tin?: null
"""


def test_promotion_request_parses_as_title_change() -> None:
    p = parse_rtr_description(PROMOTION, S)
    assert p.kind == "title_change" and p.errors == []
    assert p.employee_id == "003237" and p.effective_date == date(2026, 10, 6)
    assert p.fields["job_title"].startswith("Chuyên Viên Cấp cao Phân Tích Ngành Bất Động Sản (Senior")
    assert (p.fields["division"], p.fields["department"], p.fields["unit"]) == (
        "Nghiên Cứu",
        "Nghiên Cứu Cổ Phiếu",
        "Nghiên Cứu Ngành Bất Động Sản",
    )


def test_title_change_request_parses_as_title_change() -> None:
    p = parse_rtr_description(TITLE_CHANGE, S)
    assert p.kind == "title_change" and p.errors == []
    assert p.employee_id == "000076" and p.effective_date == date(2026, 10, 1)
    assert p.fields["job_title"].startswith("Giám Đốc Cấp Cao Quy Định & Quy trình (Senior Director")
    assert p.fields["division"] == "Tài Chính Doanh Nghiệp"
    assert p.fields["department"] == "Quy Định & Quy Trình"
