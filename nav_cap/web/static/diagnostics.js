/* Strategy outputs rendered in the existing Studio camera and BEV. */
window.StudioDiagnostics = function ($, send) {
  const methods = new Map();
  const coap = new Set(['code-only', 'code+rare-vlm']);
  const colors = {goal: '#fbbf24', path: '#38bdf8', waypoint: '#34d399', candidate: '#a78bfa'};
  const format = value => Number.isFinite(value) ? value.toFixed(1) : '—';
  const toolNames = {get_map: '查看地图', observe: '查看画面', step: '运动', mark: '记录地标',
    close_task: '结束请求', list_files: '查看文件', read_file: '读取记忆', write_file: '写入记忆'};
  let activeFrame, auxiliaryOnline = false, busy = false, recordKey = '', factKey = '';
  let busyKind = '', busyStart = 0, busyMsg = '', busyTick = null, feedbackLevel = '', inferStart = 0, inferMsg = '';

  function renderFeedback(level, text) {
    const box = $('run-message');
    if (!box) return;
    feedbackLevel = text ? level : '';
    box.className = 'run-message' + (text && level ? ' ' + level : '');
    box.replaceChildren();
    if (!text) return;
    if (level === 'busy') {
      const sp = document.createElement('span');
      sp.className = 'mini-spin';
      box.append(sp);
    } else {
      const ico = document.createElement('span');
      ico.textContent = level === 'ok' ? '✓' : level === 'error' ? '✖' : '▲';
      ico.style.fontWeight = '700';
      box.append(ico);
    }
    const span = document.createElement('span');
    span.className = 'rm-text';
    span.textContent = text;
    box.append(span);
    if (level === 'error' || level === 'warn') {
      const close = document.createElement('button');
      close.className = 'rm-close';
      close.type = 'button';
      close.title = '关闭提示';
      close.textContent = '×';
      close.onclick = () => renderFeedback('', '');
      box.append(close);
    }
  }

  function stopTicker() {
    if (busyTick) {
      clearInterval(busyTick);
      busyTick = null;
    }
  }

  function tickElapsed() {
    const now = performance.now();
    if (busy && busyStart > 0) {
      const s = ((now - busyStart) / 1000).toFixed(1);
      if (busyKind === 'step') {
        const pill = $('cam-infer-pill');
        if (pill) {
          pill.hidden = false;
          $('infer-pill-text').textContent = `${busyMsg || '单步推理中…'} · ${s}s`;
        }
        renderFeedback('busy', `${busyMsg || '单步推理中…'} (${s}s)`);
        const rsp = $('run-status-pill');
        if (rsp) { rsp.textContent = `STEP ${s}s`; rsp.className = 'pill violet'; }
      } else {
        const ov = $('cam-busy-overlay');
        if (ov) {
          ov.hidden = false;
          $('busy-stage-text').textContent = busyMsg || '后端处理中…';
          $('busy-timer').textContent = `已耗时 ${s} s · 后端正常运行中，请稍候`;
        }
        renderFeedback('busy', `${busyMsg || '正在加载…'} (${s}s)`);
        const rsp = $('run-status-pill');
        if (rsp) { rsp.textContent = `${busyKind === 'inspect' ? 'ANALYZING' : 'LOADING'} ${s}s`; rsp.className = 'pill cyan'; }
      }
    } else if (inferStart > 0) {
      const s = ((now - inferStart) / 1000).toFixed(1);
      const pill = $('cam-infer-pill');
      if (pill) {
        pill.hidden = false;
        $('infer-pill-text').textContent = `${inferMsg || '策略推理中…'} · ${s}s`;
      }
      const rsp = $('run-status-pill');
      if (rsp) { rsp.textContent = `INFERRING ${s}s`; rsp.className = 'pill violet'; }
    } else {
      stopTicker();
    }
  }

  function ensureTicker() {
    if (!busyTick) busyTick = setInterval(tickElapsed, 100);
  }

  function clearInferring() {
    inferStart = 0;
    inferMsg = '';
    if (!busy) {
      const pill = $('cam-infer-pill');
      if (pill) pill.hidden = true;
      stopTicker();
    }
  }

  function setBusy(value, text = '', kind = 'loading') {
    busy = !!value;
    if (busy) {
      inferStart = 0;
      inferMsg = '';
      if (!busyStart || busyKind !== kind) busyStart = performance.now();
      busyKind = kind || 'loading';
      busyMsg = text || '正在加载场景与策略…';
      if (busyKind === 'step') {
        if ($('cam-busy-overlay')) $('cam-busy-overlay').hidden = true;
      } else {
        if ($('cam-infer-pill')) $('cam-infer-pill').hidden = true;
      }
      tickElapsed();
      ensureTicker();
    } else {
      busyKind = '';
      busyStart = 0;
      busyMsg = '';
      if ($('cam-busy-overlay')) $('cam-busy-overlay').hidden = true;
      if (!inferStart && $('cam-infer-pill')) $('cam-infer-pill').hidden = true;
      if (!inferStart) stopTicker();
      if (text) {
        renderFeedback('warn', text);
      } else if (feedbackLevel === 'busy') {
        renderFeedback('', '');
      }
    }
    controls();
  }

  function setFeedback(level, text) {
    renderFeedback(level, text);
  }

  function clearErrorIfOffline() {
    if (feedbackLevel === 'error' && $('run-message')?.textContent?.includes('WebSocket')) {
      renderFeedback('ok', 'WebSocket 已重新连接。');
    }
  }

  function onProgress(msg) {
    const phase = msg.phase || 'loading';
    const text = msg.message || '后端处理中…';
    if (phase === 'inferring') {
      if (busy) return;
      if (!inferStart) inferStart = performance.now();
      inferMsg = text;
      tickElapsed();
      ensureTicker();
    } else if (phase === 'step') {
      setBusy(true, text, 'step');
    } else if (phase === 'inspect' || phase === 'vlm' || phase === 'san') {
      setBusy(true, text, 'inspect');
    } else {
      setBusy(true, text, 'loading');
    }
  }

  function catalog(rows) {
    const input = $('sel-method');
    const selected = input.value;
    input.replaceChildren();
    const groups = new Map();
    for (const row of rows) {
      methods.set(row.id, row);
      if (!groups.has(row.group)) {
        const group = document.createElement('optgroup');
        group.label = row.group;
        groups.set(row.group, group);
        input.append(group);
      }
      const option = new Option(row.name, row.id);
      groups.get(row.group).append(option);
    }
    if (methods.has(selected)) input.value = selected;
    selection();
  }

  function selected() {
    return methods.get($('sel-method').value);
  }

  function status(value) {
    auxiliaryOnline = !!value.aux_vlm_online;
    controls();
  }

  function controls() {
    const method = selected();
    if (!method) return;
    const isCoap = coap.has(method.id);
    const canRun = method.available && (!method.vlm || auxiliaryOnline);
    $('sel-render').disabled = method.rgb;
    if (method.rgb) $('sel-render').value = '1';
    $('sel-ticks').disabled = method.ticks != null;
    if (method.ticks) $('sel-ticks').value = String(method.ticks);
    $('instruction-control').hidden = !['navgpt3-vla', 'navharness'].includes(method.id);
    $('image-goal-control').hidden = method.group !== '图像目标';
    $('semantic-control').hidden = method.kind !== 'inspect';
    $('shield-control').hidden = isCoap || method.kind !== 'drive';
    $('video-control').hidden = isCoap || method.kind !== 'drive';
    $('run-options').hidden = method.kind !== 'drive';
    $('btn-load-run').textContent = method.kind === 'inspect' ? '加载画面' : '加载并运行';
    $('btn-load-run').disabled = !canRun || busy;
    $('btn-reset').disabled = !canRun || busy;
    $('btn-pause').disabled = !canRun || busy || method.kind !== 'drive';
    $('btn-step').disabled = !canRun || busy || method.kind !== 'drive';
    $('btn-inspect').disabled = !canRun || busy;
    const help = $('method-help');
    const text = [method.input, method.scope, method.kind === 'unreleased' ? '' :
      !method.available ? '需要安装权重' : method.vlm && !auxiliaryOnline ? '共享 VLM 服务待机' : ''].filter(Boolean).join(' · ');
    if (help.dataset.value !== text) {
      help.dataset.value = text;
      help.replaceChildren(document.createTextNode(text));
      if (method.source) addLink(help, '官方发布页', method.source);
    }
  }

  function addLink(parent, label, href) {
    const a = document.createElement('a');
    a.textContent = label;
    a.href = href;
    a.target = '_blank';
    a.rel = 'noopener';
    parent.append(a);
  }

  function surface(mode) {
    const external = !coap.has(mode);
    $('strategy-diagnostics').hidden = !external;
    $('coap-tabs').hidden = external;
    $('coap-tuning').hidden = external;
    $('tab-live').hidden = external;
    $('tab-editor').hidden = external;
    $('workspace-title').textContent = external ? '策略输入与决策' : 'CoaP 技能与语义监控';
    $('camera-title').textContent = external ? '第一视角与策略投影' : '第一视角 RGB · 开放词汇检测';
    $('bev-title').textContent = external ? '实时俯视 · 路线、测距与预测轨迹' : '实时俯视 · LiDAR 与光滑轨迹簇';
    $('bev-coap-legend').hidden = external;
    for (const id of ['btn-toggle-boxes', 'hud-tl', 'hud-vlm-rate']) $(id).hidden = external;
    for (const id of ['chk-lattice', 'chk-arrows', 'chk-groups']) $(id).closest('label').hidden = external;
  }

  function selection() {
    const method = selected();
    if (!method) return;
    controls();
    surface(method.id);
    if (activeFrame?.mode === method.id) {
      render(activeFrame);
    } else if (!coap.has(method.id)) {
      render({mode: method.id, preview: true});
    }
  }

  function updateLinks(method, frame) {
    const key = [method.id, frame.run_id, frame.done, !!frame.semantic].join('/');
    if (key === recordKey) return;
    recordKey = key;
    const links = $('evidence-links'), video = $('sample-video');
    links.replaceChildren();
    video.pause();
    video.removeAttribute('src');
    video.hidden = true;
    const base = frame.run_id ? '/api/runs/' + frame.run_id : '';
    const recording = frame.done && frame.record_video ? base + '/rgb.mp4' : method.evidence?.video;
    if (recording) {
      const button = document.createElement('button');
      button.className = 'btn sm';
      button.textContent = frame.done && frame.record_video ? '回放本次运行' : '回放验收样本';
      button.onclick = () => {
        video.src = recording;
        video.hidden = false;
        video.play().catch(() => {});
      };
      links.append(button);
    }
    if (frame.done && base) {
      addLink(links, '本次结果', base + '/result.json');
      addLink(links, '本次轨迹', base + '/trace.jsonl');
    } else if (method.evidence?.result) {
      addLink(links, '验收结果', method.evidence.result);
    }
    if (method.evidence?.layers) addLink(links, '验收语义图', method.evidence.layers);
    if (frame.semantic && base) addLink(links, '本次语义输出', base + '/semantic.json');
    if (method.source) addLink(links, '官方发布页', method.source);
  }

  function semanticOverlay(frame) {
    const overlay = $('semantic-overlay');
    const layer = frame?.semantic?.layers?.[$('semantic-layer').value];
    overlay.hidden = !layer;
    if (layer) {
      const src = 'data:image/jpeg;base64,' + layer;
      if (overlay.getAttribute('src') !== src) overlay.src = src;
    }
  }

  function render(frame) {
    if (frame.type === 'frame') activeFrame = frame;
    const method = methods.get(frame.mode);
    if (!method) return;
    if (frame.type === 'frame') {
      const wasLoading = busy && busyKind !== 'step';
      clearInferring();
      if (frame.mode === selected()?.id) {
        setBusy(false);
        if (frame.load_ms != null) {
          const clkTag = frame.clock_mode === 'realtime' ? '真实同步时钟' : '等待决策时钟';
          const poseTag = frame.exact_pose === false ? '噪声GPS' : 'RTK精确位姿';
          renderFeedback('ok', `已加载 ${method.name} · ${frame.episode_id}（${clkTag} · ${poseTag} · ${(frame.load_ms / 1000).toFixed(1)}s）`);
        } else if (frame.semantic && wasLoading) {
          renderFeedback('ok', `ROAM 语义分析完成（耗时 ${(frame.semantic.compute_ms / 1000).toFixed(1)}s，可切换上方图层查看）`);
        } else if (frame.done) {
          const okDone = frame.eval?.status === 'success';
          const critDetail = frame.eval?.critical_detail;
          const boundaryHint = critDetail && critDetail.includes('场景边界')
            ? '（已触碰仿真器隐形人行道/可通行区边界，RGB 画面中不一定有实体障碍）'
            : '';
          const endReason = critDetail || frame.eval?.reason || frame.eval?.status || '已终止';
          renderFeedback(okDone ? 'ok' : 'warn', okDone
            ? `任务完成！到达终点（得分 ${(frame.eval?.score ?? 100).toFixed(1)}）`
            : `任务结束：${endReason}${boundaryHint}（得分 ${(frame.eval?.score ?? 0).toFixed(1)}）`);
        }
      }
    }
    if (frame.mode !== selected()?.id) return;
    surface(frame.mode);
    $('hud-mode-pill').textContent = method.name;
    $('frame-hold').hidden = frame.preview !== false;
    if (!coap.has(frame.mode)) {
      const d = frame.decision || {}, s = frame.semantic, timings = frame.timings;
      $('decision-name').textContent = method.name;
      $('decision-input').textContent = method.input;
      $('decision-message').textContent = method.kind === 'unreleased' ? method.scope :
        !frame.type ? '选择任务并加载。' : method.kind === 'inspect' && !s ? '分析当前 RGB，生成可切换的三层语义地图。' :
        !d.sim_time && !d.path_m && !d.request && !d.waypoint_m && !d.menu && !s ? '等待策略首次输出。' : '';
      const facts = [
        d.goal_m && ['点目标', `前 ${format(d.goal_m[0])} m · 左 ${format(d.goal_m[1])} m`],
        d.waypoint_m && ['跟踪航点', `${format(d.waypoint_m[0])}, ${format(d.waypoint_m[1])} m`],
        d.path_m?.length && ['预测航点', d.path_m.length],
        d.image_goal && ['目标图', '#' + d.image_goal],
        d.menu && ['候选编号', d.selected],
        d.warmup && ['观测历史', `${d.warmup[0]} / ${d.warmup[1]} 帧`],
        d.request?.tool && ['最近工具', toolNames[d.request.tool] || d.request.tool],
        d.queued_ticks != null && ['工具下发', `${d.queued_ticks} tick`],
        d.sim_time != null && ['输出时间', format(d.sim_time) + ' s'],
      ].filter(Boolean);
      for (const [label, values] of Object.entries(s?.labels || {}).slice(0, 10)) {
        facts.push([label, '风险 ' + format(values.risk)]);
      }
      const factsJSON = JSON.stringify(facts);
      if (factsJSON !== factKey) {
        factKey = factsJSON;
        $('decision-facts').replaceChildren(...facts.map(([label, value]) => {
          const chip = document.createElement('span');
          chip.textContent = `${label} ${value}`;
          return chip;
        }));
      }
      $('decision-instruction-row').hidden = !d.instruction;
      $('decision-instruction').textContent = d.instruction || '';
      $('decision-summary-row').hidden = !d.decision;
      $('decision-summary').textContent = d.decision || '';
      const raw = {};
      for (const key of ['response', 'request', 'reply', 'mode_scores', 'image_scores', 'menu', 'control']) {
        if (d[key] != null) raw[key] = d[key];
      }
      if (s) Object.assign(raw, {labels: s.labels, response: s.response});
      const rawText = Object.keys(raw).length ? JSON.stringify(raw, null, 2) : '';
      $('decision-raw-row').hidden = !rawText;
      if ($('decision-raw').textContent !== rawText) $('decision-raw').textContent = rawText;
      const clkText = frame.clock_mode === 'realtime'
        ? ` · 真实时钟(延迟+${timings?.delay_ticks_total ?? 0}t)`
        : ' · 等待时钟';
      $('decision-timing').textContent = s ? `语义检查 ${format(s.compute_ms / 1000)} s` : timings && method.kind === 'drive'
        ? `策略 ${format(timings.policy_ms)} ms · 环境 ${format(timings.env_ms)} ms · ${format(timings.sim_rate)}× 仿真${clkText}` : '';
      const lines = (d.recent || []).map(item =>
        `${format(item.sim_time)} s\u2002${toolNames[item.tool] || item.tool || ''} ${item.summary || ''}`);
      const flow = $('decision-flow');
      const signature = lines.join('\n');
      if (flow.dataset.value !== signature) {
        flow.dataset.value = signature;
        flow.replaceChildren(...lines.map(line => {
          const li = document.createElement('li');
          li.textContent = line;
          return li;
        }));
      }
      if (frame.preview !== false) {
        const map = $('tool-map');
        map.hidden = !d.map_b64;
        if (d.map_b64) {
          const src = 'data:image/png;base64,' + d.map_b64;
          if (map.getAttribute('src') !== src) map.src = src;
        }
      }
      semanticOverlay(frame);
      updateLinks(method, frame);
    } else {
      semanticOverlay(null);
    }
    const d = frame.decision;
    $('view-track-legend').hidden = frame.preview === false || !(d?.path_xz || d?.goal_xz || d?.waypoint_xz);
  }

  function drawDecision(ctx, project, decision) {
    if (!decision) return;
    function path(points, color, dash = []) {
      if (!points?.length) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.setLineDash(dash);
      ctx.beginPath();
      let from = false;
      for (const p of points) {
        const xy = project(p);
        if (!xy) { from = false; continue; }
        if (!from) ctx.moveTo(...xy);
        else ctx.lineTo(...xy);
        from = true;
      }
      ctx.stroke();
    }
    function dot(point, color, label = '') {
      const xy = point && project(point);
      if (!xy) return;
      const [x, y] = xy;
      ctx.fillStyle = '#040916';
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.7;
      ctx.beginPath();
      ctx.arc(x, y, label ? 8 : 5, 0, 2 * Math.PI);
      ctx.fill();
      ctx.stroke();
      if (label) {
        ctx.fillStyle = color;
        ctx.font = '600 10px sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(label, x, y);
      }
    }
    ctx.save();
    for (const candidate of decision.candidates_xz || []) path(candidate, colors.candidate, [3, 4]);
    path(decision.path_xz, colors.path);
    ctx.setLineDash([]);
    for (const item of decision.menu || []) dot(item.point_xz, item.id === decision.selected ? colors.waypoint : colors.candidate, String(item.id));
    dot(decision.goal_xz, colors.goal);
    if (!decision.menu) dot(decision.waypoint_xz, colors.waypoint);
    ctx.restore();
  }

  function drawCamera(ctx, width, height, frame) {
    const ego = frame.telemetry?.ego, camera = frame.camera;
    if (!ego || !camera || !frame.rgb_b64 || frame.preview === false) return;
    const focal = Math.max(width, height * camera.aspect) / (2 * Math.tan(camera.fov * Math.PI / 360));
    const cosY = Math.cos(ego.yaw), sinY = Math.sin(ego.yaw);
    const cosP = Math.cos(camera.pitch), sinP = Math.sin(camera.pitch);
    drawDecision(ctx, ([x, z]) => {
      const dx = x - ego.x, dz = z - ego.z;
      const right = dx * cosY + dz * sinY;
      const forward = dx * sinY - dz * cosY - camera.forward;
      const depth = forward * cosP - camera.height * sinP;
      if (depth < .12) return null;
      const up = -camera.height * cosP - forward * sinP;
      const u = width / 2 + focal * right / depth, v = height / 2 - focal * up / depth;
      return Number.isFinite(u) && Number.isFinite(v) ? [u, v] : null;
    }, frame.decision);
  }

  async function images() {
    const files = Array.from($('method-images').files);
    if (!files.length) throw new Error('按路线顺序选择目标图。');
    if (files.length > 8) throw new Error('最多选择 8 张目标图。');
    const output = [];
    for (const file of files) {
      if (file.size > 12 * 1024 * 1024) throw new Error('请缩小单张目标图至 12 MB 以内。');
      const bitmap = await createImageBitmap(file);
      try {
        const size = Math.min(1, 640 / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(bitmap.width * size));
        canvas.height = Math.max(1, Math.round(bitmap.height * size));
        canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        output.push(canvas.toDataURL('image/jpeg', 0.8).split(',')[1]);
      } finally {
        bitmap.close();
      }
    }
    return output;
  }

  $('semantic-layer').onchange = () => semanticOverlay(activeFrame);
  $('chk-fast').onchange = () => send({cmd: 'set_view_opts', fast: $('chk-fast').checked});
  return {
    catalog, selected, selection, render, drawCamera, drawDecision, status, images,
    setBusy, setFeedback, onProgress, clearInferring, clearErrorIfOffline,
  };
};
