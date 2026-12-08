const $ = (selector) => document.querySelector(selector);
let mode = 'link';
let selectedFile = null;
let uploading = false;
let engineReady = false;
let lastSnapshot = '';
let refreshing = false;
let maxUpload = 2 * 1024 ** 3;
const terminal = new Set(['completed', 'failed', 'cancelled']);
const labels = {original: '原始音轨', mp3: 'MP3', m4a: 'M4A', wav: 'WAV', flac: 'FLAC', opus: 'Opus'};

function el(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}
function showError(message) {
  $('#form-error').textContent = message;
  $('#form-error').hidden = !message;
}
function detailError(payload) {
  if (typeof payload.detail === 'string') return payload.detail;
  if (Array.isArray(payload.detail)) {
    const messages = payload.detail.map(error => {
      const field = error.loc?.[1];
      if (field === 'url') return '请输入完整的 B 站 BV 视频链接或 BV 号；短链接请先在浏览器中打开。';
      if (field === 'formats') return '请至少选择一种支持的输出格式。';
      if (field === 'quality') return '请选择有效的音质。';
      if (field === 'audio_track') return '音轨序号必须是 1 到 32 之间的整数。';
      return null;
    }).filter(Boolean);
    if (messages.length) return [...new Set(messages)].join(' ');
  }
  return '输入设置无效，请检查视频链接、输出格式和音轨序号。';
}
async function api(url, options = {}) {
  const response = await fetch(url, {...options, headers: {'X-Sound-Extract': '1', ...options.headers}});
  const payload = await response.json();
  if (!response.ok) throw new Error(detailError(payload));
  return payload;
}
function switchTab(next) {
  mode = next;
  for (const type of ['link', 'file']) {
    $(`#${type}-tab`).classList.toggle('active', type === next);
    $(`#${type}-tab`).setAttribute('aria-selected', String(type === next));
    $(`#${type}-panel`).hidden = type !== next;
  }
  showError('');
}
$('#link-tab').addEventListener('click', () => switchTab('link'));
$('#file-tab').addEventListener('click', () => switchTab('file'));
document.querySelector('.tabs').addEventListener('keydown', (event) => {
  if (['ArrowLeft', 'ArrowRight'].includes(event.key)) {
    event.preventDefault();
    switchTab(mode === 'link' ? 'file' : 'link');
    $(`#${mode}-tab`).focus();
  }
});
$('#use-example').addEventListener('click', () => {
  $('#video-url').value = 'https://www.bilibili.com/video/BV12axe6zEHG';
  $('#video-url').focus();
});
function bytes(value) {
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(0)} KB`;
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MB`;
  return `${(value / 1024 ** 3).toFixed(2)} GB`;
}
function duration(value) {
  if (!value) return '';
  const secs = Math.round(value);
  return `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`;
}
function chooseFile(file) {
  showError('');
  if (file && file.size > maxUpload) {
    showError('文件超过 2 GB，请选择较小的视频。');
    return;
  }
  selectedFile = file;
  $('#file-label').textContent = file ? file.name : '拖入视频，或点击选择';
  $('#file-description').textContent = file ? `${bytes(file.size)} · 点击可重新选择` : 'MP4 / MKV / MOV / AVI / WebM 等，最大 2 GB';
  $('#clear-file').hidden = !file;
}
$('#video-file').addEventListener('change', (event) => chooseFile(event.target.files[0] || null));
$('#clear-file').addEventListener('click', () => { chooseFile(null); $('#video-file').value = ''; });
const dropZone = $('#drop-zone');
for (const name of ['dragover', 'dragenter']) dropZone.addEventListener(name, (event) => {
  event.preventDefault(); dropZone.classList.add('dragging');
});
for (const name of ['dragleave', 'drop']) dropZone.addEventListener(name, (event) => {
  event.preventDefault(); dropZone.classList.remove('dragging');
});
dropZone.addEventListener('drop', (event) => chooseFile(event.dataTransfer.files[0] || null));
$('#quality').addEventListener('change', () => {
  $('#quality-note').textContent = $('#quality').value === 'high'
    ? 'MP3 320 kbps · AAC 256 kbps · Opus 192 kbps'
    : 'MP3 192 kbps · AAC 160 kbps · Opus 128 kbps';
});

function upload(file, config) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/jobs/upload');
    xhr.setRequestHeader('X-Sound-Extract', '1');
    xhr.timeout = 30 * 60 * 1000;
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        const percent = Math.round(event.loaded / event.total * 100);
        $('#upload-progress progress').value = percent;
        $('#upload-progress span').textContent = percent === 100 ? '上传完成，正在创建任务…' : `正在传入本地处理引擎 ${percent}%`;
      }
    };
    xhr.onload = () => {
      try {
        const response = JSON.parse(xhr.responseText);
        if (xhr.status >= 200 && xhr.status < 300) resolve(response);
        else reject(new Error(detailError(response)));
      } catch { reject(new Error('上传失败，请确认程序仍在运行。')); }
    };
    xhr.onerror = () => reject(new Error('无法连接本地处理引擎，请确认程序仍在运行。'));
    xhr.ontimeout = () => reject(new Error('上传超时，请重新选择文件后重试。'));
    const body = new FormData();
    body.append('file', file);
    body.append('options', JSON.stringify(config));
    xhr.send(body);
  });
}
$('#extract-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (uploading) return;
  showError('');
  const formats = [...document.querySelectorAll('input[name="format"]:checked')].map(input => input.value);
  if (!formats.length) return showError('请至少选择一种输出格式。');
  const config = {formats, quality: $('#quality').value, audio_track: Number($('#audio-track').value) - 1};
  if (mode === 'link' && !$('#video-url').value.trim()) return showError('请先输入 B 站视频链接或 BV 号。');
  if (mode === 'file' && !selectedFile) return showError('请先选择本地视频。');
  uploading = true;
  $('#submit').disabled = true;
  $('#submit').firstChild.textContent = mode === 'file' ? '正在上传…' : '正在创建任务…';
  $('#upload-progress').hidden = mode !== 'file';
  try {
    if (mode === 'link') {
      await api('/api/jobs/link', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({...config, url: $('#video-url').value.trim()})});
    } else {
      await upload(selectedFile, config);
    }
    await refresh();
    $('#history-title').scrollIntoView({behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block: 'nearest'});
  } catch (error) { showError(error.message); }
  finally {
    uploading = false;
    $('#submit').disabled = !engineReady;
    $('#submit').firstChild.textContent = '开始提取';
    $('#upload-progress').hidden = true;
  }
});

function renderJobs(jobs) {
  $('#job-count').textContent = jobs.length;
  $('#empty-state').hidden = jobs.length > 0;
  const fragment = document.createDocumentFragment();
  for (const job of jobs) {
    const card = el('article', 'job');
    const top = el('div', 'job-top');
    top.append(el('div', 'job-icon', '♫'));
    const info = el('div', 'job-info');
    info.append(el('h3', 'job-title', job.title));
    const meta = el('div', 'job-meta');
    meta.append(el('span', '', job.source === 'url' ? 'B 站视频' : '本地视频'));
    if (job.duration) meta.append(el('span', '', duration(job.duration)));
    meta.append(el('span', '', job.formats.map(fmt => labels[fmt]).join(' / ')));
    meta.append(el('time', '', new Date(job.created_at * 1000).toLocaleString('zh-CN', {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'})));
    info.append(meta);
    top.append(info, el('span', `status ${job.status}`, job.stage));
    card.append(top);
    if (!terminal.has(job.status)) {
      const progress = el('div', 'job-progress');
      const track = el('div', 'progress-track');
      track.setAttribute('role', 'progressbar');
      track.setAttribute('aria-label', '任务进度');
      track.setAttribute('aria-valuenow', Math.round(job.progress));
      track.setAttribute('aria-valuemin', '0'); track.setAttribute('aria-valuemax', '100');
      const value = el('div', 'progress-value');
      value.style.width = `${Math.min(100, Math.max(0, job.progress))}%`;
      track.append(value);
      const caption = el('div', 'progress-caption');
      caption.append(el('span', '', `${job.stage} · ${Math.round(job.progress)}%`));
      const cancel = el('button', 'cancel-button', '取消任务');
      cancel.type = 'button';
      cancel.addEventListener('click', async () => {
        cancel.disabled = true;
        try { await api(`/api/jobs/${job.id}/cancel`, {method:'POST'}); await refresh(); }
        catch (error) { showError(error.message); cancel.disabled = false; }
      });
      caption.append(cancel); progress.append(track, caption); card.append(progress);
    }
    if (job.error) card.append(el('div', 'error', job.error));
    if (job.outputs.length) {
      const outputs = el('div', 'outputs');
      for (const output of job.outputs) {
        const item = el('div', 'output-item');
        const download = el('a', '', `${labels[output.format]} · ${bytes(output.size)}`);
        download.href = output.url;
        download.download = output.filename;
        download.title = `下载 ${output.filename}`;
        const preview = el('button', 'preview-button', '试听');
        preview.type = 'button'; preview.setAttribute('aria-label', `试听 ${labels[output.format]}`);
        preview.addEventListener('click', () => play(job, output));
        item.append(download, preview); outputs.append(item);
      }
      card.append(outputs);
    }
    fragment.append(card);
  }
  $('#jobs').replaceChildren(fragment);
}
function play(job, output) {
  $('#player-title').textContent = job.title;
  $('#player-format').textContent = `${labels[output.format]} · ${duration(output.duration)}`;
  $('#player-error').hidden = true;
  $('#player').hidden = false;
  $('#audio-player').src = `${output.url}?preview=true`;
  $('#audio-player').play().catch(() => { $('#player-error').hidden = false; });
}
$('#audio-player').addEventListener('error', () => { $('#player-error').hidden = false; });
$('#close-player').addEventListener('click', () => {
  $('#audio-player').pause();
  $('#audio-player').removeAttribute('src');
  $('#audio-player').load();
  $('#player').hidden = true;
});
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const jobs = await api('/api/jobs');
    const snapshot = JSON.stringify(jobs);
    if (snapshot !== lastSnapshot) { renderJobs(jobs); lastSnapshot = snapshot; }
    $('#connection-error').hidden = true;
  } catch {
    $('#connection-error').textContent = '暂时无法连接本地处理引擎，请确认启动窗口仍在运行。';
    $('#connection-error').hidden = false;
  } finally { refreshing = false; }
}
async function health() {
  try {
    const status = await api('/api/health');
    engineReady = status.ready;
    maxUpload = status.max_upload_bytes;
    $('#engine').textContent = status.message;
    $('#engine').className = `engine ${status.ready ? 'ready' : 'not-ready'}`;
  } catch {
    engineReady = false;
    $('#engine').textContent = '处理引擎未连接';
    $('#engine').className = 'engine not-ready';
  }
  if (!uploading) $('#submit').disabled = !engineReady;
}
$('#refresh').addEventListener('click', () => { refresh(); health(); });
health(); refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 1200);
setInterval(() => { if (!document.hidden) health(); }, 15000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) { refresh(); health(); } });
