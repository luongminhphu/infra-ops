# Hướng dẫn cấu hình tạo / khoá tài khoản tự động

Dành cho quản trị viên IT. Sau khi làm theo hướng dẫn này, các Job **Nhân viên mới (onboard)**, **Nghỉ việc (offboard)**,
**Thuyên chuyển** và **Đổi chức danh** tự tạo, khoá hoặc sửa tài khoản trên Active Directory, Exchange, Microsoft 365,
BioStar và ServiceDesk Plus (SDP).

> **Trạng thái:** phần Microsoft (AD, Exchange, Entra/M365) mới được thử bằng dữ liệu giả lập, **chưa chạy với tenant
> thật**. Cấu hình xong, hãy thử với một nhân viên trước (mục 6).

Cần quyền: quản trị (Admin) để tạo kết nối và nhập credential; Quản lý (Manager) để sửa *Cấu hình module*.

---

## 1. Tổng quan

### 1.1 Job nào ghi hệ thống nào

Cột "Điều kiện" nói khi nào bước chạy. **Microsoft bật** nghĩa là công tắc *Bật tích hợp Microsoft* đang bật lúc Job được
tạo. Job nháp tạo trước khi bật vẫn chạy luồng cũ (không có bước Microsoft).

| Job | Bước | Hệ thống ghi | Điều kiện |
|---|---|---|---|
| Nhân viên mới | Kế hoạch tài khoản (username / OU) | không ghi (IT chốt) | Microsoft bật |
| | Tạo tài khoản AD và remote mailbox | AD, Exchange | Microsoft bật; cần xác nhận Mã NV |
| | Gán license Microsoft 365 và chờ mailbox | Entra/M365 (Graph) | Microsoft bật |
| | Gán tài sản (In Store → In Use) | SDP | luôn chạy |
| | Tạo user BioStar | BioStar | luôn chạy |
| | Bàn giao máy và hướng dẫn | không ghi (IT đặt mật khẩu tạm trên ADUC) | Microsoft bật |
| Nghỉ việc | Vô hiệu hoá / xoá user BioStar | BioStar | luôn chạy; cần xác nhận Mã NV |
| | Vô hiệu tài khoản AD và Entra | AD, Graph (thu hồi phiên) | Microsoft bật; cần xác nhận |
| | Chuyển mailbox (nếu có yêu cầu) | làm tay | Microsoft bật |
| | Chuyển tài khoản vào Ban_Users | AD | Microsoft bật; cần xác nhận |
| | Thu hồi tài sản, chuyển tài sản về kho | SDP | luôn chạy |
| Thuyên chuyển | Kế hoạch thuyên chuyển, Cập nhật AD (thuộc tính, OU, nhóm) | AD | Microsoft bật; chạy đúng ngày hiệu lực |
| | Đổi license Microsoft 365 theo chức danh mới | Graph | Microsoft bật; đúng ngày hiệu lực |
| | Đổi nhóm quyền ra vào BioStar | BioStar | Microsoft bật; đúng ngày hiệu lực |
| | (Microsoft tắt) Gỡ khỏi nhóm cũ / Thêm vào nhóm mới | làm tay | Microsoft tắt |
| Đổi chức danh | Cập nhật chức danh trên AD (chỉ thuộc tính `title`) | AD | Microsoft bật; đúng ngày hiệu lực |
| | Đổi license Microsoft 365 theo chức danh mới | Graph | Microsoft bật; IT tick dòng cần áp dụng |
| | (Microsoft tắt) Cập nhật chức danh trên AD | làm tay | Microsoft tắt |
| Mọi Job | Cập nhật và đóng request SDP | SDP | luôn chạy |

Job riêng **lifecycle.mailbox_release** tự được lên lịch khi nhân viên nghỉ việc được giữ mailbox: hết hạn giữ thì chuyển
tài khoản sang Ban_Users.

### 1.2 Ai làm gì

- **Operator** làm Job của mình theo từng bước (wizard): kiểm tra thông tin đã điền sẵn, bấm xác nhận.
- **Supervisor / Manager** thấy toàn bộ Job, chuyển Job cho người khác (quyền `lifecycle.job.assign`).
- **Bước nguy hiểm** (tạo tài khoản AD, vô hiệu, chuyển Ban_Users, BioStar nghỉ việc) hiện hộp *Xác nhận và chạy bước này*:
  người làm **nhập lại Mã NV** của nhân viên.
- Mật khẩu: app **không bao giờ lưu hay hiện** mật khẩu. Tài khoản AD mới được đặt mật khẩu ngẫu nhiên và bắt đổi khi đăng
  nhập lần đầu; IT đặt mật khẩu tạm trong ADUC ở bước *Bàn giao máy và hướng dẫn*.

---

## 2. Chuẩn bị tài khoản dịch vụ ở từng hệ thống

Mỗi hệ thống cần **hai** tài khoản (hoặc hai bộ key): **Read** (chỉ đọc, dùng cho đồng bộ và đối soát) và **Write** (ghi,
dùng khi chạy Job). Tách để tài khoản đọc không thể sửa dữ liệu.

### 2.1 Active Directory (LDAPS)

1. Chọn **một** domain controller cố định để app trỏ tới (tránh trễ nhân bản giữa các DC).
2. Bật LDAPS (cổng 636) trên DC đó. App **chỉ** hỗ trợ LDAPS.
3. Nếu chứng chỉ DC do CA nội bộ cấp, chuẩn bị chứng chỉ CA dạng PEM (dán vào trường *CA nội bộ (PEM)*, mục 3).
4. Tạo hai tài khoản dịch vụ. Tên đăng nhập phải ở dạng **UPN** (ví dụ `svc-infraops@congty.vn`); dạng `DOMAIN\user` bị từ chối.
5. Tài khoản **Read**: đọc user trong *Base DN*.
6. Tài khoản **Write**: uỷ quyền trên OU gốc của Job (*Base OU*, mục 4) để app làm được các việc sau:
   - tạo user, đặt mật khẩu (`unicodePwd`), bật / tắt tài khoản;
   - sửa thuộc tính `employeeID`, `title`, `department`, `manager`, `telephoneNumber`, …;
   - chuyển user giữa các OU;
   - thêm / gỡ thành viên của các nhóm AD khai trong quy tắc (mục 4.5).

   Mức uỷ quyền chi tiết (ACL) do bạn quyết; app chỉ kiểm được quyền *tạo user* ở bước Kiểm tra kết nối. (chưa xác minh trên hệ thống thật)

### 2.2 Exchange hybrid (remote mailbox)

1. App gọi Exchange nội bộ qua WinRM/PowerShell từ xa. Chỉ hai lệnh được phép: `Get-RemoteMailbox` và `Enable-RemoteMailbox`.
2. Mở endpoint PowerShell của Exchange qua **HTTPS**, ví dụ `https://exchange.congty.local/PowerShell`. App từ chối `http://`.
3. Chọn kiểu xác thực **NTLM** (mặc định). Dù chọn NTLM hay **Basic**, app luôn kiểm tra chứng chỉ máy chủ và không có tuỳ chọn tắt.
4. Tài khoản **Read** cần chạy được `Get-RemoteMailbox`. Tài khoản **Write** cần thêm `Enable-RemoteMailbox`
   (ví dụ vai trò Recipient Management). Bước Kiểm tra kết nối **không** kiểm được quyền `Enable-RemoteMailbox`
   (vì kiểm sẽ có tác dụng phụ), nên quyền này chỉ lộ ra khi chạy Job thật.
5. Chứng chỉ máy chủ Exchange do CA nội bộ cấp hoặc tự ký: dán PEM của CA (hoặc của chính chứng chỉ tự ký) vào *CA nội bộ (PEM)*.

### 2.3 Entra / Microsoft 365 (Microsoft Graph)

1. Trong Entra admin center, tạo một **App registration** (ứng dụng chỉ chạy bằng quyền ứng dụng, không đăng nhập người dùng).
2. Ghi lại **Tenant ID** (dạng GUID) và **Client ID**.
3. Tạo một **Client secret** và ghi lại cột **Value** ngay (chỉ hiện một lần; không phải *Secret ID*). Ghi cả ngày hết hạn: app bắt buộc khai.
4. Cấp quyền **Application** cho Microsoft Graph, rồi bấm **Grant admin consent**. Bước Kiểm tra kết nối đọc quyền từ token và cần:
   - đọc người dùng và đọc giấy phép (`/users`, `/subscribedSkus`);
   - gán giấy phép / đặt vị trí sử dụng: `LicenseAssignment.ReadWrite.All` **hoặc** `User.ReadWrite.All`;
   - thu hồi phiên đăng nhập: `User.RevokeSessions.All` **hoặc** `User.ReadWrite.All`.

   Tên quyền đọc cụ thể (ví dụ `User.Read.All`) do bạn chọn đủ để đọc hai danh sách trên. (chưa xác minh trên hệ thống thật)
5. Chỉ hỗ trợ **client secret**; chưa hỗ trợ chứng chỉ cho Graph.
6. Entra Connect phải đang đồng bộ OU chứa người dùng mới lên Entra. Các bước license **chờ** user xuất hiện trên Entra.
7. OU giữ mailbox (mục 4.4) phải nằm trong phạm vi đồng bộ; OU Ban_Users phải **ngoài** phạm vi đồng bộ để Entra xoá user.

### 2.4 BioStar 2

1. Tạo tài khoản BioStar **Read** (xem user, nhóm người dùng, nhóm quyền ra vào, thiết bị).
2. Tạo tài khoản **Write** là **Administrator**, hoặc **Operator có quyền quản lý User** (tạo, sửa, vô hiệu hoá user).
3. Nếu BioStar dùng chứng chỉ tự ký, để tắt *Kiểm tra chứng chỉ SSL* trong kết nối (mục 3).

### 2.5 ServiceDesk Plus

1. **Tài khoản đọc dùng chung** (Read, cho đồng bộ nền): một technician có quyền đọc request, tài sản, người dùng. Tạo API key cho technician này.
2. **Khoá cá nhân của từng người làm Job:** mỗi Operator / Supervisor là một technician trên SDP, có quyền ghi request, worklog, tài sản.
   Mỗi người tự tạo API key của mình rồi nhập ở **Khoá API của tôi** (mục 5).
3. Trên SDP, key tạo ở: ảnh đại diện → Hồ sơ cá nhân → Tạo API key.
4. SDP phải có sẵn các trạng thái tài sản dùng trong app (mặc định *In Use*, *In Store*, *Expired*, *Disposed*, *Inventory*,
   *In Repair*, *To Be Returned*) và trạng thái request để đóng (mặc định *Resolved*). Xem mục 4.6.

---

## 3. Khai báo kết nối trong app

Vào menu **Kết nối hệ thống** (cần quyền quản trị cho các bước ghi).

### 3.1 Tạo hồ sơ cho từng hệ thống

1. Bấm **Thêm kết nối**. Hộp **Thêm kết nối hệ thống** mở ở "Bước 1/2: thông tin máy chủ".
2. Chọn **Loại hệ thống**, đặt **Tên kết nối**, chọn **Môi trường** (*Production* hoặc *Test*).
3. Điền **Địa chỉ máy chủ (Base URL)**, ví dụ:

   | Hệ thống | Loại hệ thống | Ví dụ địa chỉ |
   |---|---|---|
   | AD | Active Directory (LDAPS) | `ldaps://dc.congty.local:636` |
   | Exchange | Microsoft Exchange (PowerShell từ xa) | `https://exchange.congty.local/PowerShell` |
   | Entra/M365 | Microsoft Graph (Entra ID / Microsoft 365) | `https://graph.microsoft.com/v1.0` |
   | BioStar | Suprema BioStar 2 | `https://biostar.congty.local` |
   | SDP | ServiceDesk Plus | `https://sdp.congty.local:8080` (bản on-prem không có `/app/...`) |

4. Điền các trường riêng của từng loại:
   - **AD:** *Base DN* (ví dụ `DC=congty,DC=local`), *CA nội bộ (PEM)*, *Timeout (giây)*.
   - **Exchange:** *Kiểu xác thực WinRM* (NTLM / Basic), *Tên cấu hình PowerShell* (mặc định `Microsoft.Exchange`),
     *CA nội bộ (PEM)*, *Timeout thao tác (giây)*.
   - **Graph:** *Tenant ID*, *Timeout (giây)*. Địa chỉ Graph và máy chủ xác thực là cố định (chỉ hỗ trợ cloud toàn cầu).
   - *CA nội bộ (PEM)*: chỉ dán chứng chỉ (cả dòng BEGIN/END CERTIFICATE). App từ chối khoá riêng (PRIVATE KEY).
   - Không ghi tài khoản hoặc mật khẩu trong địa chỉ máy chủ.
   - **BioStar:** *Kiểm tra chứng chỉ SSL*.
   - **SDP:** *Phiên bản* (On-prem / Cloud), *Kiểm tra chứng chỉ SSL*, *Data center (Cloud)*.
5. Giữ công tắc **Bật kết nối** bật. Bấm **Tiếp: nhập credential**.
6. Khi sửa kết nối: đổi máy chủ, cổng hoặc *CA nội bộ (PEM)* sẽ **xoá credential đã lưu**, cần nhập lại;
   với SDP, Khoá API cá nhân của mọi người cũng bị xoá. Đổi cấu hình khác
   thì giữ credential nhưng phải bấm *Kiểm tra kết nối* lại.

### 3.2 Credential Read và Write

1. Mở kết nối vừa tạo. Trang có hai khung: **Credential Read** (đọc dữ liệu cho đối soát và báo cáo) và
   **Credential Write** (ghi dữ liệu khi thực thi workflow).
2. Bấm **Nhập credential** ở từng khung. Phương thức xác thực theo hệ thống:

   | Hệ thống | Phương thức | Trường |
   |---|---|---|
   | AD, Exchange, BioStar | Tên đăng nhập / mật khẩu | *Tên đăng nhập*, *Mật khẩu* |
   | Graph | OAuth2 client credentials | *Client ID*, *Client secret* |
   | SDP on-prem | API key / Auth token | *API key* |
   | SDP Cloud | OAuth2 refresh token | *Client ID*, *Client secret*, *Refresh token* |

3. Nhập *Ngày hết hạn* để dashboard nhắc. Bắt buộc với Graph; với AD / Exchange nên nhập theo chính sách đổi mật khẩu.
4. **Tách quyền:** Read dùng tài khoản chỉ đọc; Write dùng tài khoản có quyền ghi. **Không có credential Write thì mọi
   thao tác ghi bị khoá.** Chỉ quản trị mới nhập credential Write và kiểm tra credential Write.
5. Giá trị secret được mã hoá khi lưu và không hiện lại. Với API key / client secret app hiện 4 ký tự cuối để nhận biết; với mật khẩu thì không.

### 3.3 Kiểm tra kết nối

1. Ở mỗi khung credential, bấm **Kiểm tra kết nối**. Bước kiểm tra **không ghi dữ liệu**.
2. Đọc từng bước trong kết quả. Bước và quyền được kiểm:

   | Hệ thống | Kiểm được | Không kiểm được |
   |---|---|---|
   | AD | DNS, TLS, *Bind LDAP*, *Tìm kiếm trong base DN*, quyền *Tạo người dùng (create user)* | quyền sửa, đổi OU, nhóm |
   | Exchange | DNS, TLS, *Mở phiên PowerShell*, *Đọc remote mailbox* | quyền `Enable-RemoteMailbox` |
   | Graph | *Lấy token Microsoft Entra*, đọc giấy phép, đọc người dùng, quyền ghi / thu hồi phiên (đọc từ token) | tác dụng thực của quyền ghi |
   | BioStar | *Đăng nhập BioStar*, đọc người dùng / nhóm người dùng / nhóm quyền ra vào / thiết bị | quyền tạo / sửa / vô hiệu hoá user |
   | SDP | *Xác thực API*, đọc request / tài sản / người dùng | quyền ghi worklog, cập nhật tài sản, đính kèm |

3. Mọi bước phải **ok** (không *fail*) trước khi sang mục 4. Bước *warn* nghĩa là thiếu quyền đọc, đọc hint để sửa.

---

## 4. Cấu hình module Vòng đời

Vào **Cấu hình module** của module Vòng đời nhân sự (cần quyền `lifecycle.settings.manage`, mặc định Manager).
Trang là một form dài; bấm **Lưu cấu hình** ở cuối. Mọi thay đổi được ghi vào Nhật ký kiểm tra.

### 4.1 Kết nối sử dụng

1. Khung **Kết nối sử dụng**: chọn **ServiceDesk Plus** và **BioStar**. Để *Tự động* thì app lấy kết nối Production đang bật đầu tiên.
2. Nếu có nhiều BioStar, chọn **đích danh** hệ thống chính: Job tạo và khoá user ở đây. BioStar khác (máy cũ) chỉ thêm ở
   **BioStar đọc thêm (chỉ để đối soát)**; Job không ghi vào đó.

### 4.2 Bật Microsoft

1. Khung **Tích hợp Microsoft (AD · Exchange · M365)**: bật công tắc **Bật tích hợp Microsoft**.
2. Chọn **Kết nối Exchange**, **Kết nối Active Directory**, **Kết nối Microsoft Graph** (để *Tự động* nếu chỉ có một hồ sơ mỗi loại).
3. Điền **Tên miền UPN** (phần sau `@`, ví dụ `congty.com.vn`) và **Base OU** (mục 4.4). **Hai ô này bắt buộc khi bật**, thiếu thì không lưu được.
4. **Tên miền remote routing**: ví dụ `congty.mail.onmicrosoft.com`. Để trống thì chính sách Exchange quyết định.
5. **Usage location**: mã quốc gia 2 chữ, mặc định `VN`. Bắt buộc để gán license.
6. **Chờ đồng bộ Entra (giờ)** (mặc định 3) và **Chờ mailbox (giờ)** (mặc định 2): quá hạn thì bước báo lỗi.

### 4.3 Quy tắc đặt username

1. Mục **Thứ tự đặt tên đăng nhập**: app thử từ trên xuống, tên đã có người dùng thì thử kiểu kế tiếp.
2. Ví dụ cho "Nguyễn Thanh Bình": `binh.nt`, `binh.nt2`, `binh.nguyen`, `binh.nguyenthanh`, `binh.nt3`.
3. Dùng nút lên / xuống để đổi thứ tự, nút xoá để bỏ kiểu không dùng. Giới hạn username (sAM) 20 ký tự.
4. UPN = username + `@` + *Tên miền UPN*. IT còn sửa được username ở bước **Kế hoạch tài khoản** của từng Job.

### 4.4 OU trong Active Directory

Mục **Active Directory OU** (nhập dạng DN):

1. **Base OU**, ví dụ `OU=Users,DC=corp,DC=local`: user ngoài OU này không bao giờ bị app đụng tới. Mọi OU khác phải nằm trong đó.
2. **OU mặc định**: dùng khi không có dòng ánh xạ nào khớp.
3. **OU Ban_Users**: nơi chuyển user nghỉ việc.
4. Mục **Giữ mailbox khi nghỉ việc**:
   - **OU giữ mailbox**: nằm trong Base OU, khác Ban_Users (không lồng nhau), và nằm trong phạm vi Entra Connect.
   - **Số ngày giữ mailbox** (mặc định 90).
   - Khi quản lý yêu cầu giữ mailbox, tài khoản vào OU này; hết hạn một Job riêng chuyển sang Ban_Users.

### 4.5 Quy tắc OU, nhóm AD, nhóm quyền ra vào BioStar theo phòng ban

1. Mục **Ánh xạ OU theo tổ chức**: bấm **Thêm dòng ánh xạ** cho mỗi phòng ban.
2. Điền **Khối**, **Phòng**, **Bộ phận**. Ô trống khớp mọi giá trị; dòng khớp cụ thể nhất (nhiều ô khớp nhất) thắng.
3. **OU DN**: OU nhận tài khoản của phòng này, ví dụ `OU=Kinh doanh,DC=corp,DC=local`. Để trống nếu dòng chỉ khai nhóm.
4. **Nhóm AD (mỗi DN một dòng)**: nhóm AD của phòng. Thuyên chuyển thêm nhóm của phòng mới và gỡ nhóm của phòng cũ.
5. **Nhóm quyền ra vào BioStar (ID, phân cách bằng dấu phẩy)**: áp dụng cho onboard và thuyên chuyển.
6. Mỗi dòng phải có ít nhất một trong: OU, nhóm AD, nhóm quyền ra vào BioStar.
7. **OU chứa nhóm AD** (ví dụ `OU=Groups,DC=corp,DC=local`): nhóm khai trong quy tắc phải nằm trong OU này. Để trống thì không kiểm.

### 4.6 License Microsoft 365 theo cấp (ma trận)

1. License gắn theo **cấp bậc** (hàng của ma trận), không gắn theo phòng ban. Vào khung **Ma trận cấp phát thiết bị**, bấm tên hàng để sửa.
2. Trong mục **License M365** của hàng, điền **SKU ID** (GUID) và tên hiển thị. Lấy SKU ID ở Microsoft 365 admin center → Billing → Licenses.
3. Mỗi hàng có tối đa 10 SKU. SKU sai định dạng GUID hoặc trùng thì không lưu được.
4. Hàng không có license thì bước gán license tự bỏ qua. SKU không có trong tenant, hoặc hết license, thì bước báo lỗi.
5. Cấp bậc của nhân viên được suy ra từ chức danh (hoặc band) trong request RTR. Đổi chức danh chỉ **đề xuất**
   license theo chức danh mới (dòng nào cũng mặc định *không chọn*; IT tick rồi xác nhận bằng Mã NV).

### 4.7 BioStar, SDP và request RTR

Khung **Job onboard / offboard**:

1. Mục **BioStar**: bấm **Tải danh sách nhóm từ BioStar**, rồi chọn **Nhóm người dùng cho nhân viên mới**,
   **Nhóm quyền ra vào mặc định** và **Hiệu lực user tới ngày**. User BioStar được tạo với `user_id` = Mã NV.
2. **Khi offboard**: *Vô hiệu hoá user và gỡ nhóm quyền (giữ lịch sử)* hoặc *Xoá user khỏi BioStar*.
   Các hệ thống BioStar phụ luôn chỉ **vô hiệu hoá**: nhập credential **Write** cho từng hệ thống, nếu thiếu thì bước báo lỗi để khoá tay.
3. **Trạng thái request khi đóng Job** (ví dụ `Resolved`) phải là tên trạng thái có thật trên SDP.
4. Khung **Request RTR trên ServiceDesk Plus**: **Tên người yêu cầu (requester)**, **Đọc request trong (ngày)**, và các nhãn
   (*Nhãn trong nội dung request*). Request thuyên chuyển có thể ghi giá trị mới / cũ dưới nhãn khác: dùng
   **Nhãn riêng cho request Thuyên chuyển** và kiểm bằng 3 đến 5 request thật.
5. Khung **Loại biến động**: gán mỗi giá trị trong request cho cách xử lý: *Nhân viên mới*, *Thử việc → chính thức*,
   *Thuyên chuyển*, *Đổi chức danh*, *Nghỉ việc*, *Bỏ qua*. Từ khoá "thăng chức", "chức danh" tự nhận là *Đổi chức danh* nếu chưa gán tay.
6. Khung **User và tài sản trên ServiceDesk Plus**: **Trường Mã NV của user SDP**, các trạng thái tài sản (*đang sử dụng*, *trong kho*, *chờ thanh lý*, …).

### 4.8 Site của kho thiết bị

1. Khung **Kho thiết bị theo site** (mục **Site của kho thiết bị**): tick site mà kho dùng, ví dụ HO SITE.
2. **Không tick site nào = tắt lọc:** kho dùng tài sản của mọi site. Danh sách site lấy từ lần đồng bộ gần nhất; chưa có thì chạy đồng bộ rồi quay lại.
3. Khi bật: tài sản ngoài site hoặc chưa có site không được gợi ý. Sửa site trên SDP trước khi bật.
4. Việc nhận hàng tạo tài sản mới với site mặc định HO SITE, kể cả khi lọc tắt (Phase 77). Trường `site` chưa thử trên SDP thật.

---

## 5. Khoá API cá nhân SDP ("Khoá API của tôi")

**Vì sao bắt buộc:** Job onboard / offboard / thuyên chuyển / đổi chức danh bạn phụ trách, nhận hàng và chuyển việc đọc và
ghi SDP bằng **key của chính bạn**, để SDP ghi nhận đúng người thực hiện. App **không bao giờ** dùng lại key chung thay thế.
Đồng bộ nền vẫn dùng credential Read dùng chung.

Việc của mỗi người làm Job:

1. Trên SDP: ảnh đại diện → Hồ sơ cá nhân → Tạo API key (technician của bạn).
2. Trong app: bấm tên tài khoản ở góc trên → **Khoá API của tôi**.
3. Ở thẻ kết nối ServiceDesk Plus bấm nhập key, dán **API key**, bấm **Lưu key**.
4. Bấm **Kiểm tra** để xác nhận key dùng được. Key không hiển thị lại, chỉ thấy 4 ký tự cuối.
5. Cần đổi: **Thay key**. Cần bỏ: **Xoá key** (các việc dùng key này sẽ chờ).

**Khi thiếu key:** bước chạm SDP **dừng ở trạng thái chờ** với thông báo "chưa nhập API key cá nhân…". Không phải lỗi.
Người phụ trách nhập key xong, bước **tự chạy lại**. Key được dùng là của người được giao Job; không có thì người đã bấm
**Bắt đầu**, không có nữa thì người tạo Job.

---

## 6. Kiểm tra trước khi dùng thật

1. **Kiểm tra kết nối** mọi hồ sơ, cả Read lẫn Write (mục 3.3). Sửa hết bước *fail*.
2. Mọi người làm Job nhập và **Kiểm tra** Khoá API của tôi (mục 5).
3. Tạo hoặc mở một Job thử (nhân viên thật, ít rủi ro). Ở trang Job bấm **Thêm** → **Xem trước các bước**. Hộp
   *Xem trước các bước (không thay đổi dữ liệu)* liệt kê điều từng bước sẽ làm, không ghi gì.
4. Ở bước **Kế hoạch tài khoản**, kiểm username, UPN, OU, quản lý. Chốt kế hoạch.
5. Chạy từng bước. Ở bước tạo tài khoản AD, nhập lại Mã NV để xác nhận. Sau bước, kiểm trong ADUC: tài khoản đúng OU,
   `employeeID` đúng Mã NV, mailbox đã bật.
6. Kiểm trên Entra / M365 admin center: user đã lên, license đúng.
7. Mã NV là chuỗi: giữ số 0 đầu (ví dụ `003551`). Kiểm xem `employeeID` có đồng bộ lên Entra không: app tìm user Entra theo trường này. (chưa xác minh trên hệ thống thật)

> Tính năng "Chạy thử" toàn bộ Job (Phase 79) **chưa có**; hiện chỉ có *Xem trước các bước* ở trên.

---

## 7. Khắc phục sự cố thường gặp

| Thông báo / hiện tượng | Nguyên nhân | Cách xử lý |
|---|---|---|
| *Địa chỉ phải bắt đầu bằng ldaps://* / *Chỉ hỗ trợ LDAPS.* | Địa chỉ AD không bắt đầu bằng `ldaps://` | Dùng `ldaps://dc.congty.local:636` |
| *Tên đăng nhập AD phải ở dạng UPN* | Tài khoản dịch vụ AD nhập kiểu `DOMAIN\user` | Nhập dạng UPN `svc@congty.vn` |
| *Bind LDAP thất bại … sai mật khẩu* / *tài khoản bị khoá* | Sai mật khẩu hoặc tài khoản dịch vụ bị khoá | Kiểm tra tài khoản, mật khẩu, chứng chỉ LDAPS |
| *Không kết nối được LDAPS* / *Lỗi LDAP* | DC, cổng 636, CA nội bộ hoặc tài khoản | Kiểm tra DC, cổng 636, dán đúng CA vào *CA nội bộ (PEM)* |
| *Active Directory từ chối thao tác* | Tài khoản Write thiếu quyền trên OU | Uỷ quyền cho tài khoản Write (mục 2.1) |
| *Tạo người dùng (create user)* không đạt ở Kiểm tra kết nối | Tài khoản không được tạo user ở Base DN | Uỷ quyền tạo user |
| *Chứng chỉ máy chủ Exchange không hợp lệ* | CA nội bộ chưa khai | Thêm CA vào *CA nội bộ (PEM)* |
| *Hết thời gian chờ Exchange* | Firewall hoặc timeout thấp | Mở cổng 443, tăng *Timeout thao tác (giây)* |
| *Xác thực Exchange thất bại* | Sai tài khoản hoặc kiểu xác thực | Kiểm tra *Kiểu xác thực WinRM* |
| *Exchange chỉ được kết nối qua HTTPS* | Hồ sơ cũ dùng `http://` | Đổi sang `https://`, nhập lại credential |
| *Đây là Secret ID* | Dán nhầm cột Secret ID của Entra | Dán cột **Value** |
| *Exchange chưa thấy tài khoản (chờ đồng bộ AD)* | Bước tự thử lại sau 60 giây | Chờ; nếu kéo dài, kiểm tra đồng bộ AD → Exchange |
| *Lấy token Microsoft Entra thất bại* | Sai Tenant ID, Client ID, hoặc client secret hết hạn | Kiểm tra 3 giá trị này, tạo secret mới nếu hết hạn |
| Graph 403: *Ứng dụng Entra chưa được cấp quyền (API permissions) và admin consent* | Thiếu quyền ứng dụng hoặc chưa Grant admin consent | Cấp quyền mục 2.3 và bấm Grant admin consent |
| Graph 429 | Microsoft giới hạn tốc độ | Thử lại sau |
| *Quá N giờ user … chưa lên Entra ID* | Entra Connect chưa đồng bộ OU của user | Kiểm tra phạm vi đồng bộ; tăng *Chờ đồng bộ Entra (giờ)* |
| *SKU … không có trong tenant* / *Hết license …* | SKU sai hoặc hết license | Kiểm tra SKU ID ở ma trận; mua thêm license |
| *Quá N giờ mailbox Exchange Online chưa sẵn sàng* | Mailbox chưa lên | Kiểm tra remote routing, tăng *Chờ mailbox (giờ)* |
| *Mã NV … có N tài khoản trên AD* | Trùng `employeeID` | Xử lý thủ công trên AD |
| *Username đã bị dùng* / *UPN … đã tồn tại trên Entra ID* | Trùng tên | Huỷ Job và tạo lại, hoặc sửa trên AD |
| *Chưa cấu hình tên miền UPN* | Thiếu *Tên miền UPN* | Điền ở mục 4.2 |
| *Đăng nhập BioStar thất bại* | Sai tài khoản hoặc bị khoá | Kiểm tra tài khoản BioStar |
| BioStar 403: *Tài khoản BioStar cần quyền tương ứng (Operator/Administrator)* | Tài khoản thiếu quyền | Gán quyền (BioStar: Settings → Account); Write cần quyền quản lý User |
| *Kiểm tra Base URL trỏ tới BioStar 2* / SDP | Sai địa chỉ | Sửa Base URL (SDP on-prem không có `/app/...`) |
| SDP: *API key không hợp lệ hoặc đã hết hạn* | Key sai hoặc hết hạn | Tạo lại key trên SDP, nhập lại |
| SDP: *Technician … chưa có quyền với module này* | Role của technician thiếu quyền | Cấp quyền ở SDP Admin → Roles |
| *Kiểm tra kết nối lỗi SSL* với SDP / BioStar | Chứng chỉ tự ký hoặc CA nội bộ | Tắt *Kiểm tra chứng chỉ SSL* hoặc thêm CA (xem [cài đặt Ubuntu + Docker, mục 10.1](install-ubuntu-docker.md#101-sdp--biostar-dùng-chứng-chỉ-ca-nội-bộ)) |
| Bước đứng ở trạng thái chờ: *… chưa nhập API key cá nhân* (`personal_credential_missing`) | Người phụ trách chưa nhập key | Nhập ở **Khoá API của tôi** (mục 5); bước tự chạy lại |
| Job không có bước AD / mailbox / license | Job tạo khi Microsoft còn tắt | Bật Microsoft rồi tạo Job mới |
| *Bật Microsoft cần khai báo OU gốc … và tên miền UPN* | Thiếu *Base OU* hoặc *Tên miền UPN* | Điền hai ô này |
| *OU phải nằm trong OU gốc* | OU khai ngoài *Base OU* | Sửa DN |

---

## 8. Giới hạn cần biết

- **Chưa chạy với tenant thật.** AD, Exchange, Entra/M365 chỉ được thử bằng dữ liệu giả lập. Thử với một nhân viên trước.
- Điều cần kiểm lần đầu trên tenant thật: `employeeID` có đồng bộ lên Entra không; `usageLocation` của user đồng bộ;
  `RemoteRoutingAddress`; thời gian license / mailbox lên *Enabled*.
- **Không lưu, không hiện mật khẩu.** IT đặt mật khẩu tạm trong ADUC.
- **Không Kerberos.** Chỉ LDAPS với tài khoản dịch vụ.
- Graph chỉ hỗ trợ client secret (chưa có chứng chỉ).
- App chỉ làm việc với đúng **một** tài khoản AD theo `employeeID`, từ chối tài khoản `adminCount=1` và DN ngoài *Base OU*.
- Exchange: chỉ `Get-RemoteMailbox` và `Enable-RemoteMailbox`. Chuyển mailbox sang shared / forward vẫn làm tay.
- Chưa cập nhật chức danh trên SDP (SDP nhập user từ AD qua LDAP).
- Bước ghi **không tự rollback**: lỗi giữa chừng thì bước dừng và báo, IT xử lý.
