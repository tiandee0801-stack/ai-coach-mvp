# AI Coach 手机 MVP 接口契约

## V1.5 独立咨询

入口为 `/consult.html`。工作空间由同一浏览器的服务器凭据确定，独立咨询和既有训练会话使用各自的接口和记录。

| 接口 | 契约 |
| --- | --- |
| `GET /api/consultations` | `{consultations:[{id,title,language,updatedAt}]}` |
| `GET /api/consultations/{id}` | `{consultation:{id,title,language,updatedAt,revision,turns}}` |
| `POST /api/consultations/{id}/turns` | `{requestId,expectedRevision,language:'en',message}` 或把 `message` 换成 `directionId`。返回 `{consultation}`。创建时修订号为 `0`，提交一条消息即可开始。 |
| `POST /api/consultations/{id}/feedback` | 在本浏览器空间提交已保存的答复轮次 `turnId` 和至少一项 `helpful`、`solved`。每项为布尔值或 `null`，未传保持，`null` 撤回。返回 `{feedback:{helpful,solved}}`。 |
| `DELETE /api/consultations/{id}` | `{deleted:true}`。该咨询的内容移除，保留无正文的删除标记阻止旧请求重建。 |

咨询和请求 ID 为 32 位小写十六进制。每轮保存 `{id,requestId,input,result,createdAt}`。`result.kind` 为 `clarify`、`directions`、`answer`、`limited` 或 `review`，包含实际生成方式、来源及相应版本。方向选择仅接受该咨询刚提供的选项。重试须复用原请求标识，原请求及修订号一致时直接回读结果。应用按服务端状态区分先前已保存、等待中、修订过期与生成失败。

反馈只接受 `result.kind=answer` 的轮次。回读时可选的 `turn.feedback` 保存两项选择。没有该字段或维度为 `null` 均表示未知。更新反馈不改变修订号或会话顺序，删除咨询同时删除反馈。无权访问或目标不存在返回 404，非法值、额外字段和非答复轮次返回 422。

起步建议可以有一个或多个方向。没有符合条件的方向时说明限制。只有当前轮的有效选项可以选中。对器械有疑问时先请求确认。短追问只承接本次咨询内紧邻的已回答动作，新的独立咨询不继承条件。服务端给模型传送选定的资料和受控问题。

默认本机监听。`--lan-address` 仅用于明确选择的本机私有 IPv4 局域网地址，按该 URL 验证 Host 和同源请求。手机通过局域网访问时，模型推理仍在 Mac。浏览器 Cookie 丢失或过期后会失去旧空间入口，服务器数据不会随之删除。

## 既有训练会话契约

This is an upgrade under existing life-fitness, preserving previous server/dist/data and runtime. New server ports 8870 QA,8872 presentation, per-browser isolated SQLite. Frontend no access code, PWA. Runtime on current local Qwen3 (reproduction runtime only); design history 2023.06–2024.11. Do not claim current GoodGYM iOS or Qwen3 existed then.

## JSON API

Responses errors {error,code}; status 400/403/404/409/422/429/502/503. Success mutations generally full state or {session,...state}; frontend may refetch state after mutation. timestamps ISO.

- GET /api/health -> {app:'life-coach-mvp',coach:{available,label},vision:{available,exercises},version}
- GET /api/state -> {profile:null|{goal,experience,equipment,minutes,limitations,note,updatedAt},exercises:[...],templates:[...],sessions:[...],issues:[...],videoJobs:[...],knowledge:{version,count,method}}
- POST /api/profile same profile fields as old API but minutes int5..120, equipment 'none'|'dumbbell'|'gym', goal habit/strength/learn, experience beginner/regular, limitations none/needs_review, note<=500.
- POST /api/sessions {templateId, idempotencyKey, title?, exercises?:[{exercise,sets:1..10,reps:0..100,weight:0..300}], acknowledged:true} -> state + activeSessionId. Author predefined templates are editable sequencing examples, not professional prescription. Require saved profile; profileSnapshot immutable. Do not clear ongoing session when new created.
- POST /api/sessions/{id}/action {action:'start'|'pause'|'resume'|'finish'|'abandon', expectedRevision:int} -> state. states draft/active/paused/awaiting_feedback/completed/abandoned. start/continue and revision strict.
- POST /api/sessions/{id}/set {slotIndex:int, setIndex:int, completed:bool, actualReps:0..1000,weight:0..300,expectedRevision} -> state. no auto completion from video.
- POST /api/sessions/{id}/observation {jobId,slotIndex,correctedCount:int|null,correctionReason,expectedRevision} -> state. Verify completed video job in same db and exercise matches slot. Preserve original count/quality separate from user count. no frames in session state; keep sourceUrl by job ref.
- POST /api/sessions/{id}/feedback {completion:'completed'|'partial'|'not_done',perceivedEffort:1..10|null,discomfort:'none'|'yes'|'unsure',note<=600,expectedRevision} ->state; transitions awaiting_feedback->completed; changing completed feedback allowed revision and invalidate summary.
- POST /api/coach {sessionId, message<=800} -> {answer:{id,kind:'answer'|'clarify'|'review'|'out_of_scope',text,mode:'local-model'|'rule-boundary',model,sources:[{id,title,url}],createdAt},...state}. Real model uses scoped retrieved cards + session snapshot incl linked observations, latest feedback and recent chat. Never says sees raw video. Model failure explicit 502, no fake successful text.
- POST /api/sessions/{id}/summary {} -> {summary,...state}. Only after feedback; summary cites actual sets/observations/feedback; immutable snapshot/revision check before commit. Real LLM explanation plus deterministic factual table separately.
- POST /api/issues {sessionId,answerId?,jobId?,category:'answer'|'count'|'analysis'|'upload'|'record'|'other',description<=600,consent:bool} ->state. Issue visible to own visitor; material references only if consent.
- POST /api/issues/{id}/review {status:'open'|'reviewing'|'resolved',note<=600,expectedRevision} ->state. Real local reviewer/owner demonstration workflow (not networked professional service); explicit UI description, self-review not claim professional review. note required resolved. preserve audit trail. Backend stores linked context only consented.
- GET /api/export all visitor data JSON (no raw video)
- DELETE /api/sessions/{id} ->state; DELETE /api/jobs/{id} ->state. User confirmation handled UI. Keep linked summary fields if media deleted, mark mediaDeleted.
- POST /api/video?side=left|right&exercise=... raw file ->202 {jobId,status}. Reuse current shared visual manager, independent visitor DB/media. GET /api/jobs/{id} detailed. /media/{id}.mp4 Range playback; ID isolation. Existing 5 exercises ids squat,pushup,bicep_curl,lateral_raise,overhead_press.

Session shape: {id,title,templateId,status,revision,createdAt,updatedAt,profileSnapshot,exercises:[{exercise,name,sets,reps,weight,completedSets:[{setIndex,actualReps,weight,completed}],observations:[{jobId,originalCount,confirmedCount,quality,correctionReason,exercise,summary,sourceUrl,mediaDeleted}]}],chats:[answer objects + user message],feedback:null|object,summary:null|object}. ActiveSession from frontend route or latest incomplete session.

## Python split

- domain.py API: `DomainError(message,code='invalid_input',status=400)`, `Store(db_path)` initializes isolated business tables; `.handle(method,path,body)` handles all business routes except /coach,/summary,/video/jobs/media/health. `.state()`, `.context(session_id)`, `.append_answer(session_id,message,answer)` returns state, `.save_summary(session_id,summary,expected_revision)` returns state. Root adapter verifies model uses given revision then appends. Domain reads video_jobs table created by reusable visual manager. Catalog/data may be owned domain agent. `context` returns {session,profile,history}; not all visitor medical notes unrelated sessions.
- coach_service.py API: `CoachService()` `.info()` returns {available,label}, `.answer(context,message)` returns answer object w/o id/time; `.summarize(context)` returns {text,mode,model,sources,...}. Real local MLX persistent model, lock/timeout; boundary explicit. Use bounded generation and source id validation. Domain agent incorporates only 5 allowed actions. `knowledge_info()` returns metadata.
- Frontend only web/* uses above API, no mock mode, no backend secrets. Visual design training-centered, polished light warm offwhite + deep navy/orange (distinct from Pivot black/lime). Main nav train/coach/history/issues/my. Video as part of session, coach reads same session. Manual record allowed when no video. All buttons real. Timer client local rest stopwatch no server medical decision. PWA assets shell only; private API/media no cache.
