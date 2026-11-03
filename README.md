# trofeo-lcd

Thermalright Trofeo Vision 9.16 LCD (USB 0416:5408)용 PC 상태 + Claude / Codex 사용량 대시보드.
USB 프로토콜은 [haven80/trofeo-lcd-rs](https://github.com/haven80/trofeo-lcd-rs) 참고.

## 실행

```
uv sync
uv run dashboard.py                 # LCD 출력 (기본 180도 회전, --no-rotate로 해제)
uv run dashboard.py --preview a.png # 한 프레임을 PNG로 저장
```

콘솔 없이 실행: `start.vbs` (시작프로그램 폴더의 `trofeo-dash.vbs`가 로그인 시 호출)

Windows 11 기본 폰트(Bahnschrift, Segoe UI Variable, Segoe Fluent Icons)를 사용한다.

## 화면

시계 | CPU | GPU | 메모리(RAM·VRAM·드라이브) | 네트워크·디스크 | Claude | Codex

- 사용량 바의 흰 세로선은 리셋 주기 중 지난 시간 비율. 막대가 선을 앞서면 소진 속도가 빠르다는 뜻
- 현재 속도로 리셋 전에 한도에 닿으면 `limit in ~1h 20m` 표시
- 빨강/주황은 위험 신호에만 사용 (RAM·VRAM·드라이브 용량, GPU 온도, AI 한도). CPU/GPU 부하는 색을 바꾸지 않음

## 데이터 소스

- PC: psutil, NVML (NVIDIA GPU)
- Claude: `~/.claude/.credentials.json` OAuth 토큰으로 `api.anthropic.com/api/oauth/usage` 조회 (5시간/주간/모델별 사용률, 서버 severity), `~/.claude/projects/**/*.jsonl`에서 오늘 시간대별 토큰 집계
- Codex: `~/.codex/sessions/**/rollout-*.jsonl`의 `token_count` 이벤트 (rate_limits, 토큰)
