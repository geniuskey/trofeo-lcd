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

## 데이터 소스

- PC: psutil, NVML (NVIDIA GPU)
- Claude: `~/.claude/.credentials.json` OAuth 토큰으로 `api.anthropic.com/api/oauth/usage` 조회 (5시간/주간 사용률), `~/.claude/projects/**/*.jsonl`에서 오늘 토큰 집계
- Codex: `~/.codex/sessions/**/rollout-*.jsonl`의 `token_count` 이벤트 (rate_limits, 토큰)
