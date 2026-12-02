# Báo cáo cá nhân — Day 18 · Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên · Nguyễn Vũ Hoàng
- MSSV · `2A202603491`
- Commit mã nguồn dùng để chạy toàn bộ log · `8e1e72a2558c08cfa154212e6d2fae9275b3d8d3`
- Môi trường kiểm chứng · Windows 11 Pro, Python 3.14.6, pytest 8.4.2. Core chạy offline với ngưỡng compact 600 token ước lượng và giữ 4 message gần nhất.
- Repo hiện tại · [GitHub](https://github.com/bacphan204-tech/K5-L3A-Track3-Day18-NguyenVuHoang-2A202603491-MemorySystems4Agent)

Từ thư mục gốc, tạo môi trường Python và chạy các lệnh dưới đây. Các thư mục `state/pytest-*` là thư mục tạm riêng cho pytest.

```powershell
python -m venv .venv
$python = ".venv/Scripts/python.exe"
& $python -m pip install -r lab/config/requirements.txt
& $python lab/tools/check_frozen.py
& $python lab/tools/test_lab.py --smoke -q --basetemp state/pytest-smoke
& $python lab/tools/test_lab.py lab/tests/autograder -q --basetemp state/pytest-core
& $python lab/tools/test_lab.py lab/tests/student -q --basetemp state/pytest-student
& $python lab/tools/test_lab.py -q --basetemp state/pytest-full
& $python lab/src/benchmark.py
& $python lab/src/benchmark.py
```

## Thiết kế bộ nhớ

**Nhớ trong thread.** Baseline dùng các tin nhắn trong thread đang mở. Chẳng hạn, sau khi người dùng giới thiệu tên, Baseline trả lời được khi hỏi lại ngay trong thread đó. Mở thread khác thì thông tin tên chưa có. Hai agent tách lịch sử theo cặp user và thread. API đếm chỉ nhận thread ID, nên nếu một ID công khai được nhiều user dùng, bộ đếm trả tổng của các thread nội bộ tương ứng. Benchmark cấp ID riêng cho mỗi thread. [Baseline](../../lab/src/agent_baseline.py) · [Advanced](../../lab/src/agent_advanced.py)

**Hồ sơ bền vững.** Advanced lưu các mục như tên, nghề, nơi ở và sở thích trong `User.md` riêng của từng user. Mỗi trường có một giá trị đang dùng. Khi đọc lại bằng instance mới, giá trị đến từ file. ID chứa thành phần đường dẫn bị từ chối, còn một số ID cần mã hóa thành tên thư mục để tránh va chạm trên Windows. Ghi thông qua file tạm cùng thư mục rồi thay thế file đích giúp người đọc tránh gặp một bản đang ghi dở. Hàm sửa văn bản thay lần khớp đầu tiên. [Kho nhớ](../../lab/src/memory_store.py)

**Compact trong thread.** Khi tổng ước lượng của lịch sử và summary vượt ngưỡng, phần cũ được thu gọn thành các fact và một số trích đoạn ngắn. Lần compact sau đọc cả summary trước đó, nên fact đã nén vẫn có thể được giữ. Tin nhắn gần nhất được giữ nguyên nội dung và thứ tự. Ngưỡng là điều kiện kích hoạt. Một message dài hoặc riêng nhóm message gần nhất đã vượt ngưỡng thì prompt vẫn có thể lớn hơn ngưỡng. [Kho nhớ](../../lab/src/memory_store.py)

Trong ca ngoài dataset, người dùng đổi nơi ở từ Phan Rang sang Bảo Lộc. Câu hỏi có Nam Định và câu kể đi công tác ở Hà Nội không đổi nơi ở. Kết quả trả Bảo Lộc, đồng thời loại cả ba địa danh cũ hoặc nhiễu. User thứ hai dùng cùng ID thread vẫn nhớ Nam Định. Phân biệt được hai trường hợp này quan trọng vì câu trả lời liệt kê cả giá trị cũ lẫn mới vẫn có thể được điểm khi benchmark chỉ tìm chuỗi. [Test cá nhân](../../lab/tests/student/test_agents.py)

## Benchmark offline

### Standard · 10 conversation, 101 lượt học và 14 câu recall

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 3032 | 13483 | 0.000 | 0.000 | 0 | 0 |
| Advanced | 2492 | 17635 | 1.000 | 5.000 | 382 | 0 |

### Long-Context Stress · 1 conversation, 16 lượt học và 3 câu recall

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2931 | 23498 | 0.000 | 0.000 | 0 | 0 |
| Advanced | 2745 | 8403 | 1.000 | 5.000 | 299 | 11 |

Hai lần chạy từ state sạch cho đầu ra giống nhau từng byte. Trong một suite, mỗi agent nhận cùng hội thoại theo cùng thứ tự. Sau từng conversation, mỗi câu recall dùng một thread mới. Hồ sơ Advanced được giữ giữa các conversation trong suite. Các bộ đếm gồm cả lượt học và lượt recall. [Benchmark](../../lab/src/benchmark.py) · [Log benchmark](../../lab/results/benchmark.txt)

- **Token hội thoại** cộng ước lượng của user và assistant trong từng lượt. Ước lượng chung lấy số ký tự sau khi bỏ khoảng trắng ở hai đầu, chia 4 rồi làm tròn lên.
- **Token prompt** cộng ngữ cảnh thực tế ở từng lượt. Advanced tính cả hồ sơ, summary và tin nhắn gần nhất. Input hiện tại được tính một lần trong prompt. Cùng một tin nhắn cũ có thể được tính lại khi còn nằm trong ngữ cảnh ở lượt sau.
- **Recall** là trung bình điểm từng câu. Sau khi chuẩn hóa NFC và `casefold()`, đủ chuỗi kỳ vọng được 1, một phần được 0,5, không khớp hoặc kỳ vọng rỗng được 0.
- **Quality** bằng `4 × tỷ lệ chuỗi kỳ vọng khớp + điểm gọn` trên mỗi câu recall. Điểm gọn bằng 1 nếu có ít nhất một chuỗi khớp và câu trả lời có từ 1 đến 60 từ theo bộ tách từ đơn giản. Các câu được lấy trung bình trong suite. Điểm 5 ở đây chỉ cho thấy câu trả lời ngắn và chứa đủ chuỗi yêu cầu.
- **Memory growth** là chênh lệch kích thước hồ sơ UTF-8 trước và sau suite, tổng hợp qua các user. **Compactions** cộng số lần nén của các thread học và recall.

### Phân tích kết quả

Ở Standard, Advanced xử lý thêm **4.152 token prompt ước lượng**, khoảng **30,8%**, dù số token hội thoại thấp hơn Baseline. Trong các thread ngắn, profile vẫn đi kèm từng lượt và chưa có lần compact nào để bù chi phí đó. Advanced nhớ đủ 14/14 câu recall. Baseline được hỏi ngay ở thread trống nên đạt 0 điểm cross-session, dù vẫn nhớ được trong thread cũ.

Ở Stress, Advanced xử lý **8.403** token prompt so với **23.498** của Baseline, giảm **15.095 token**, khoảng **64,2%**, sau **11 lần compact**. Advanced vẫn nhớ đủ 3/3 câu recall. Mức tăng 299 byte trong Stress và 382 byte trong Standard chỉ đo file hồ sơ, trong khi summary và tin nhắn gần nhất giữ trong RAM.

Các quy tắc trích fact có thể bỏ sót cách diễn đạt lạ. Một fact nhận sai có thể tồn tại qua nhiều phiên. Summary dạng trích đoạn có thể mất chi tiết hoặc bỏ mất chủ đề cũ khi vượt số đoạn giữ lại. Test nhiều lần compact kiểm tra fact ổn định còn tồn tại, còn kết quả benchmark chỉ phản ánh các câu recall có trong hai bộ dữ liệu. Hai cột token dùng phép ước lượng ký tự để so tải tương đối.

## Test và một lỗi đã sửa

Bốn test cốt lõi kiểm tra sửa đúng một lần trong `User.md`, giữ nguyên recent messages qua nhiều lần compact, nhớ lại sau khi mở instance khác và giảm prompt trên thread dài. Các ca bổ sung kiểm tra correction ngoài dataset, cùng ID thread giữa hai user, confidence, TTL, lỗi provider và cấu hình giữ 0 message. Kết quả cuối gồm **27 autograder pass**, **9 test cá nhân pass**, **20 kiểm tra hạ tầng pass**, tổng **56 pass**. Checker xác nhận **39/39 file khóa**. [Autograder](../../lab/results/pytest-core.txt) · [Test cá nhân](../../lab/results/pytest-student.txt)

Khi chạy cả suite, test phân tích cú pháp báo lỗi `U+FEFF` do PowerShell ghi BOM vào đầu các file Python vừa sửa. Chuyển về UTF-8 không BOM và LF đã xử lý lỗi. Máy kiểm chứng cũng từ chối truy cập thư mục tạm pytest mặc định với `WinError 5`, nên lệnh tái hiện ở trên dùng `--basetemp` dưới `state/`.

## Bonus

**B1 · Confidence threshold.** Lời khẳng định rõ ràng về nơi ở được chấm 0,95, còn câu có dấu hiệu phỏng đoán như “có lẽ” được chấm 0,45. Cùng một ca thử, ngưỡng 0,40 cho phép câu phỏng đoán đổi Long Xuyên thành Vị Thanh. Ngưỡng 0,70 giữ Long Xuyên và chỉ chuyển sang Vị Thanh khi câu xác nhận rõ được nhập sau đó. Điểm tin cậy là trọng số theo quy tắc. Nó có thể bỏ lỡ một thông tin đúng nhưng được nói dè dặt. [Log đối chứng](../../lab/results/bonus-confidence-decay.txt)

**B2 · Memory decay.** Chế độ TTL bật qua `enable_preference_decay` và áp dụng cho những sở thích có thời điểm ghi nhận. Tên, nghề và nơi ở nằm ngoài chính sách này. Test dùng đồng hồ giả với TTL 10 giây. Ở giây thứ 10, món bánh đúc đã hết hạn, trà sen vẫn còn nhờ được xác nhận lại ở giây thứ 6, và tên Phương được giữ. Agent đối chứng tắt TTL vẫn nhớ bánh đúc. Bản ghi hết hạn được lọc khỏi hồ sơ dùng để trả lời và vẫn nằm trong file. TTL quá ngắn có thể làm mất recall cho sở thích vẫn đúng. [Log đối chứng](../../lab/results/bonus-confidence-decay.txt)

Để chạy riêng hai đối chứng:

```powershell
& $python lab/tools/test_lab.py lab/tests/student -q -s -k "confidence_threshold or decay_retains" --basetemp state/pytest-bonus
```

**B3 · Live mode.** Demo dùng provider `custom` với endpoint tương thích OpenAI của llama.cpp trên localhost, model Qwen2.5-0.5B-Instruct Q4_K_M và dữ liệu giả lập. Sau khi cập nhật Hà Nội thành Hội An, cả hai chế độ của Advanced đạt recall 1/1 qua instance mới. Baseline đạt 0/1 trong cả hai chế độ. Ở lượt recall của Advanced, estimator offline cho 17 token prompt, estimator live cho 91, còn server báo 123 input token và 13 output token. Live thêm hướng dẫn hệ thống và bao ngữ cảnh theo giao thức chat. Demo đo một tình huống và thời gian từng lượt có thể thay đổi theo máy. [Log live](../../lab/results/bonus-live.txt)

Tạo môi trường riêng cho live. Bản kiểm chứng dùng llama.cpp Windows x64 CPU `b12916` và `langchain-openai==1.8.5`. Tải model theo nguồn cuối đoạn, đặt file GGUF ở `state/day18-live/qwen.gguf` và giải nén bản llama.cpp vào `state/day18-live/bin`. SHA-256 của GGUF đã dùng là `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`. [llama.cpp b12916](https://github.com/ggml-org/llama.cpp/releases/tag/b12916) · [Hướng dẫn llama-server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) · [Qwen GGUF](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/blob/12145bd1d629190a4d44254073650877954d02c9/qwen2.5-0.5b-instruct-q4_k_m.gguf)

```powershell
python -m venv state/day18-live-venv
$livePython = "state/day18-live-venv/Scripts/python.exe"
& $livePython -m pip install -r lab/config/requirements.txt langchain-openai==1.8.5

# Chạy server ở terminal riêng
& ./state/day18-live/bin/llama-server.exe -m ./state/day18-live/qwen.gguf --alias qwen2.5-0.5b-instruct --host 127.0.0.1 --port 18218 -c 2048 -t 4 -n 48

# Ở terminal khác, từ root repo
$livePython = "state/day18-live-venv/Scripts/python.exe"
$env:LLM_PROVIDER = "custom"
$env:LLM_MODEL = "qwen2.5-0.5b-instruct"
$env:LLM_TEMPERATURE = "0"
$env:CUSTOM_BASE_URL = "http://127.0.0.1:18218/v1"
$env:LAB_FORCE_OFFLINE = "0"
& $livePython lab/src/benchmark.py --live-demo
```

Chạy model local không phát sinh hóa đơn API. Chi phí vận hành gồm tải khoảng 491 MB trọng số, tài nguyên CPU/RAM và thời gian suy luận. Nếu chuyển sang provider từ xa thì profile và ngữ cảnh có thể được gửi ra ngoài máy và phát sinh phí theo token của provider. Model vẫn có thể hiểu sai fact hoặc làm theo chỉ dẫn lẫn trong lịch sử. Demo này chỉ xác nhận đường chạy `custom` trên endpoint local.

## Tự đánh giá và hỗ trợ AI

| Phần | Mục tiêu tự đối chiếu | Bằng chứng |
|---|---:|---|
| C1–C3 | 5 + 10 + 15 | Estimator chung, CRUD và compact qua nhiều lần |
| C4 | 10 | Baseline nhớ trong thread và đếm token theo lượt |
| C5–C6 | 15 + 10 | Recall sau khi tạo lại instance, correction và tách user |
| C7–C8 | 10 + 10 | Đủ 6 chỉ số và hai lần chạy cùng đầu ra |
| C9–C10 | 5 + 10 | Test cá nhân, báo cáo và log |
| **Bắt buộc** | **100/100** | Mức tự đối chiếu theo rubric |
| **Bonus B1–B3** | **3 + 3 + 4 = 10/10** | Đối chứng confidence, TTL và live local |

Codex hỗ trợ triển khai, viết test, chạy đối chứng và soạn bản thảo báo cáo từ log. Các lệnh và log ở trên cho phép chạy lại trên commit mã nguồn đã ghi. Việc duyệt bài và tự chấm cuối do người nộp thực hiện. Nguồn dùng để đối chiếu là đề lab, hợp đồng phép đo, rubric và tài liệu live đã dẫn. [README](../../README.md) · [Hợp đồng](../../docs/contracts.md) · [Rubric](../../docs/RUBRIC.md)
