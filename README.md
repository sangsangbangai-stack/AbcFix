# Alembic Cache Fix (AbcFix)

Blender add-on: edit the shape an Alembic cache (Mesh Sequence Cache) produces **in edit mode**, key the fixes over time, and **bake** them into a new `.abc`.

씬 안의 Alembic 캐시가 만드는 모양을 **에디트 모드로 고치고**, 고친 것을 **애니메이션 키로 시간에 따라 켜고 끄고**, **Bake** 로 새 .abc 에 반영하는 Blender 애드온입니다. Blender 5.2 에서 확인 (매니페스트 최소 4.2).

## 설치
[Releases](https://github.com/sangsangbangai-stack/AbcFix/releases) 의 `abc_fix-0.1.0.zip` →
Blender → Edit → Preferences → Get Extensions → 오른쪽 위 ▾ → **Install from Disk**.
패널: 3D 뷰 N 패널 → **AbcFix** 탭.

직접 빌드: `blender --command extension build --source-dir abc_fix --output-dir .`

## 사용 순서
1. 캐시 오브젝트 선택 (여러 개 가능, 예: 얼굴 + 몸) → 고칠 프레임으로 이동 → **Edit at Frame**.
   - 그 프레임의 캐시 모양 (이미 만든 수정 포함, 서브디비전 같은 뒤쪽 모디파이어는 뺀 것)이 임시 편집 메시로 나오고 에디트 모드로 들어감. 원본은 잠시 숨김.
   - 버텍스 / 엣지 / 페이스 이동 · 회전 · 스케일, 프로포셔널 편집 등 보통 에디트 도구 그대로. **점 추가 · 삭제는 안 됨** (Commit 이 거부 → 되돌리고 다시).
2. **Commit** → 고친 만큼이 수정 하나 (셰이프 키 `F0200` 처럼 프레임 이름)로 저장되고 원본이 다시 보임. **Cancel** = 버림.
   - 키 자동 생성: Ramp In / Out (기본 10) → 값 0 (f-10) → 1 (f) → 0 (f+10). Ramp 0 = 그쪽은 계속 유지.
   - "Add to active fix" 를 켜고 Commit 하면 새 수정 대신 목록에서 선택한 수정에 더함.
3. 수정 목록: 값 슬라이더 = 보통 애니메이션 속성 (슬라이더 위에서 I 키, 또는 **Key Value** 버튼으로 현재 프레임에 키). 체크 = 끄기, **Go to Fix Frame**, **Delete Fix**. **All fixes** = 전체 세기 (키 가능).
   그래프 에디터에서 곡선을 보려면 "Only Show Selected" 를 끄세요 (수정 데이터는 숨은 오브젝트 `ABCFIX_<이름>` 의 셰이프 키).
4. **Bake to Alembic** (활성 오브젝트의 캐시 파일 기준): 같은 abc 를 읽는 오브젝트 전부를 씬 프레임 범위로 `<원본이름>_fix_v001.abc` (원본 옆, 번호 자동 증가)에 쓰고 → 그 오브젝트들을 새 파일로 바꾸고 → 체크 프레임 (시작 · 중간 · 끝 · 수정 프레임들)에서 bake 전 모양과 비교 → 같으면 수정 모디파이어를 지움 (수정 데이터는 `ABCFIX_<이름>__baked_v001` 로 남김). 다르면 되돌리고 에러 (파일은 남김).
   **원본 .abc 는 절대 덮어쓰지 않음.** 다시 고치면 새 파일 위에 같은 순서로 → `_fix_v002`.

## 구조
- 수정 = 캐시 바로 뒤 지오메트리 노드 모디파이어 `ABCFIX` (노드 그룹 `ABCFIX_Offset`): 숨은 holder 메시 (점만, 위치 0)의 셰이프 키를 섞은 값을 점 번호대로 더함.
  애드온이 없는 Blender (렌더 팜 등)에서도 그대로 적용됨 (일반 지오메트리 노드 + 셰이프 키).
- 캐시 오브젝트의 메시가 에셋에서 링크된 라이브러리 오버라이드여도 동작 (링크 메시는 직접 에디트 불가라 임시 편집 메시를 씀).
- Bake = Blender 내장 Alembic 내보내기 (flatten, UV 포함, 노멀 · 헤어 · 파티클 제외, Viewport 평가). 새 파일의 오브젝트 경로는 `/<오브젝트>/<메시>` 로 바뀌고 모디파이어의 Object Path 도 자동으로 바꿈.
- 점 개수가 프레임마다 바뀌는 캐시는 대상 아님 (번호로 더하기 때문).
- Blender 5.x 지오메트리 노드 모디파이어 입력 (`modifier.properties.inputs.<id>.value`)과 이전 방식 (`modifier["<id>"]`) 둘 다 지원.

## 테스트
`tests/test_abcfix.py` — 실제 샷 파일에서 저장 없이: 두 오브젝트 동시 에디트 → Commit → 시간별 값 (램프 0 / 1 / 0, 중간값, 안 움직인 점 0) → Bake → bake 된 파일이 수정 모양과 같은지.

```
blender -b --factory-startup <shot.blend> --python tests/test_abcfix.py -- <CacheFile 이름> <출력 폴더>
```
0.1.0: 캐시 오브젝트 18개 (bake 4 s) · 57개 (트랜스폼 키 포함, bake 6 s) 샷에서 ALL_OK, bake 전후 차이 0.

## License
GPL-3.0-or-later (Blender add-on). See [LICENSE](LICENSE).
