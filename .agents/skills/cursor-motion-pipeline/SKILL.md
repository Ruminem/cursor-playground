---
name: cursor-motion-pipeline
description: Create or review character cursor sprites and animation in cursor-playground win-cursor. Use for role-specific sprite cels, pointer compositing, motion QA, and private asset review; not for generic website UI.
---

# Character cursor motion pipeline

## 범위와 승인
- `win-cursor/`의 캐릭터 커서 아트·모션·포인터 합성과 검수에만 적용한다. 일반 UI나 전역 프롬프트로 확대하지 않는다.
- 저장소 `AGENTS.md`와 기존 작업 규칙을 따른다. 워크플로·전역 설정을 변경하거나 외부 도구를 설치하지 않는다.

## 조사와 아트 잠금
- 승인된 견종·스타일·비율·색·역할별 포즈와 원본을 찾아 기준으로 잠근다. 참조가 불명확하면 추측으로 확정하지 않는다.
- 현재 역할·selector 매핑·프레임·타이밍·합성·핫스팟·classic fallback과 실제 빌드 경로를 읽는다.
- 17개 역할 × 기본값 포함 11개 selector 변형의 적용 관계를 기록한다. 실제 변형과 fallback을 구분한다.
- 변형에 의존하는 역할만 추가 생성한다. fallback은 실제 매핑·크기·앵커·핫스팟을 측정해 유효성을 확인한다.
- 알려진 fallback을 새 변형이나 완료된 신규 아트로 바꿔 부르지 않는다.
- 역할별 의미에 맞는 준비·주동작·회복·정지 구간과 프레임 순서·hold 시간을 정한다.
- 일괄 적용 전 대표 시안을 작은 범위로 만들고, 승인된 기존 owner-only 사이트·스레드에서 방향 승인을 받는다.
- Dot은 아트 방향·시안 선택·시각 판단을 맡는다. 실제 Codex에 맡긴 기계 작업만 Codex 수행으로 보고한다.
- 병렬 작업이 승인되면 파일 소유 범위를 나누고 같은 파일을 동시에 수정하지 않는다.

## 원화와 모션 제작
- 승인된 참조와 편집 대상을 명시한다. 로컬 편집 대상은 먼저 열어 확인한다.
- 각 애니메이션의 전체 투명 strip을 네이티브 `$imagegen` 편집 한 번으로 요청한다.
- 각 칸은 별도로 그린 완전한 캐릭터 cel이어야 한다. 셀 크기·여백·순서·동작·보존 조건을 프롬프트에 명시한다.
- 벡터 대체물, 전체 캐릭터의 warp·크기·폭·알파 변형, 정지 그림을 움직이는 루프로 위장하는 방식을 쓰지 않는다.
- 독립 움직임 레이어는 실제로 따로 그린 동작에만 사용한다. 요청 밖 포즈와 승인된 역할별 포즈를 보존한다.
- 실제 투명 alpha를 유지한다. 승인 결과는 지정한 비공개 에셋 위치에 버전별로 보존한다.
- 타이밍은 고유 cel의 hold로 표현한다. 시간 연장을 위해 중복 그림을 추가하지 않는다.
- 한 스트립 안에는 공통 배율 하나만 적용한다. 역할별 발·몸통 앵커를 기록하고 변형 간 캐릭터 비율을 유지한다.
- 프레임마다 임의로 확대·축소하지 않는다. 얼굴·몸통·접지·여백의 연속성과 모든 프레임의 잘림 여부를 확인한다.

## 포인터 합성
- 포인터 glyph는 캐릭터 원화와 분리하고 기존 렌더러에서 합성한다.
- 기존 glyph의 모양·동작 규칙을 보존하고 클릭점은 프레임 전체에서 고정한다. glyph 움직임을 캐릭터 모션으로 계산하지 않는다.
- 포인터와 몸의 겹침은 명시적으로 의도한 경우만 허용한다.
- 앞발이 걸치는 연출은 자연스러운 앞발 하나로 표현한다. 별도 앞발 레이어가 실제 발과 중복되거나 팔다리를 늘리지 않게 한다.
- 레이어 순서·관통·가림·관절·발 개수를 프레임별로 확인한다.

## 검수와 기계 검증
- 변경 범위의 모든 역할과 적용 가능한 변형을 검사한다. 전체 테마 변경이면 17개 역할·11개 selector 관계를 빠짐없이 확인한다.
- glyph를 제외한 개 부분만 비교해 눈에 보이는 프레임 차이와 역할 간 일반 포즈 재사용을 확인한다.
- 프레임/contact sheet와 실행 미리보기를 함께 본다. 32px·64px 실물 크기 및 확대에서 검사한다.
- 정상 속도와 느린 속도로 재생하며 가독성·접지·연속성·고정 핫스팟·잘림·마지막→첫 프레임 연결을 확인한다.
- 원화 자체의 결함과 브라우저 재생·합성 결함을 구분한다. 정적 시트만 보고 재생 검증을 완료했다고 하지 않는다.
- 기계 검사는 저장소 전체 빌드가 필요할 때만, win-cursor에서 `python test_stamp.py`와 `python build.py`를 사용한다. 상세 경로와 Windows 커서 로드·클릭점 검사 기준은 `.github/workflows/check.yml`을 확인한다.

## 보존과 전달
- 미리보기는 승인된 동일 owner-only 사이트·스레드를 재사용한다. 실험 아트나 공개 변경을 임의로 배포하지 않는다.
- 사용자 승인과 접근 권한을 확인한 Notion 목적지에 승인 원본·편집 가능한 자료·프레임 순서·hold·앵커·핫스팟·레이어·검증 결과·미리보기·재현 해시를 버전별로 보존한다.
- 이전 버전을 덮어쓰지 않는다. 비공개 URL·페이지 ID·자격 증명은 하드코딩하지 않으며 실제 릴리스 확인 전 `사용함`을 바꾸지 않는다.
- 공개 아트 export는 별도 승인을 받는다. 완료 보고에는 실제 수행자·저장 위치·검증 근거·fallback·미확인 사항을 구분한다.
- 선택적 비실행 참고 자료이며 설치·실행 의존성이 아니다: [기본 imagegen](https://github.com/openai/skills/blob/main/skills/.system/imagegen/SKILL.md), [sprite-pipeline](https://github.com/openai/plugins/blob/main/plugins/game-studio/skills/sprite-pipeline/SKILL.md), [2dimg2motion](https://github.com/WU-HAOTIAN34/2dimg2motion/blob/main/SKILL.md).
