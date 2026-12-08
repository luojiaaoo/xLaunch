import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Checkbox, Drawer, Form, Input, InputNumber, Modal, Select, Space, Tag, Upload } from 'antd'
import { CopyOutlined, DownloadOutlined, PlayCircleOutlined, UploadOutlined } from '@ant-design/icons'
import hljs from 'highlight.js/lib/core'
import bash from 'highlight.js/lib/languages/bash'
import 'highlight.js/styles/github.css'
import apiGuideUrl from '../../docs/api-integration.md?url&no-inline'
import { request } from './api'
import { copyText } from './clipboard'
import { buildCurlScript, harnessUrl, inputUploadPath, signTestToken, skillUploadPath, testTokenPath } from './testRequests'

hljs.registerLanguage('bash', bash)

const leaderboardPath = 'leaderboard.md'
const summaryPath = 'leaderboard-summary.md'
const eventLimit = 200
const eventTime = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3, hourCycle: 'h23',
})
const dependencyFields = [
  { manager: 'apt', label: 'APT 系统包', example: 'ffmpeg' },
  { manager: 'python', label: 'Python 包', example: 'pandas>=2,<3' },
  { manager: 'npm', label: 'npm 包', example: 'sharp@^0.34' },
]

const briefing = new File([
  '任务：查询 XSCT 的最新大模型榜单。使用 MCP 的实时数据，选取可核实的前五名并标注榜单来源。',
], 'briefing.txt', { type: 'text/plain' })

const skill = new File([
  '---\nname: leaderboard-report\ndescription: 根据 MCP 榜单输出大模型排名报告\n---\n',
  '先读取上传的任务附件，再调用榜单 MCP 工具。\n',
  `在 ${leaderboardPath} 中用表格记录前五名的排名、模型名称和可用分数，并附上来源。\n`,
  `在 ${summaryPath} 中概述榜首、主要发现和数据缺失情况，并附上来源。\n`,
  '调用 output_structured_data 提交来源和排名，核对 JSON 与两份 Markdown 的内容一致。\n',
  '通过 output_file 逐个提交输出文件。\n',
], 'SKILL.md', { type: 'text/markdown' })

const defaults = {
  user_id: 'leaderboard-demo',
  timeout_minutes: 10,
  use_example_files: true,
  output_files: [leaderboardPath, summaryPath].join('\n'),
  prompt: '读取上传的任务附件并参考技能说明。调用 XSCT MCP 的 get_leaderboard 查询大模型榜单。'
    + '根据输出 JSON Schema 调用 output_structured_data，提交来源、排名、模型名称和分数，缺失分数填 null。'
    + '在指定的输出文件中分别写入前五名明细和榜单摘要，通过 output_file 逐个提交。最后用有序列表简述实际处理步骤。',
  mcp: JSON.stringify({ xsct: { type: 'streamable-http', url: 'https://xsct.ai/mcp' } }, null, 2),
  schema_properties: JSON.stringify({
    source: { type: 'string', description: '本次查询使用的 XSCT 榜单链接或名称。' },
    models: {
      type: 'array',
      description: '按榜单名次排列的前五个可核实模型。',
      items: {
        type: 'object',
        properties: {
          rank: { type: 'integer', description: '模型在原榜单上的名次，从 1 开始。' },
          name: { type: 'string', description: '模型在榜单上显示的完整名称。' },
          score: { type: ['number', 'null'], description: '榜单公布的模型分数，缺失时填 null。' },
        },
      },
    },
  }, null, 2),
}

async function harnessRequest(url, token, { json, body, signal } = {}) {
  const headers = { Authorization: `Bearer ${token}` }
  if (json) {
    headers['Content-Type'] = 'application/json'
    headers.Accept = 'text/event-stream'
  }
  const response = await fetch(url, {
    method: json || body ? 'POST' : 'GET',
    headers,
    body: json ? JSON.stringify(json) : body,
    signal,
  })
  if (response.ok) return response
  const payload = await response.json().catch(() => ({}))
  if (Array.isArray(payload.detail)) {
    throw new Error(payload.detail.map(({ loc, msg }) => `${loc.join('.')} ${msg}`).join('；'))
  }
  throw new Error(payload.detail ?? `请求失败（${response.status}）`)
}

async function fetchTestToken(systemId, signal) {
  const { token } = await request(testTokenPath(systemId), { method: 'POST', signal })
  return token
}

function downloadFile(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function lines(value) {
  return value?.split(/\r?\n/).map((line) => line.trim()).filter(Boolean) ?? []
}

function optionalJson(value, label) {
  if (!value?.trim()) return undefined
  try {
    return JSON.parse(value)
  } catch {
    throw new Error(`${label}格式无效。`)
  }
}

function buildTestPlan(values, inputs, skills) {
  const outputFiles = lines(values.output_files)
  const schemaProperties = optionalJson(values.schema_properties, '输出字段定义')
  if (!outputFiles.length && schemaProperties == null) {
    throw new Error('请至少填写输出文件路径或输出字段定义。')
  }
  const init = {}
  for (const { manager } of dependencyFields) {
    const packages = lines(values.init?.[manager])
    if (packages.length) init[manager] = packages
  }
  const managers = Object.keys(init)
  return {
    inputFiles: inputs.length ? inputs.map((file) => file.originFileObj ?? file)
      : values.use_example_files ? [briefing] : [],
    skillFile: skills[0]?.originFileObj ?? skills[0] ?? (values.use_example_files ? skill : null),
    managers,
    payload: {
      user_id: values.user_id.trim(),
      prompt: values.prompt,
      timeout_minutes: values.timeout_minutes ?? undefined,
      output_files: outputFiles.length ? outputFiles : undefined,
      mcp: optionalJson(values.mcp, 'MCP JSON'),
      schema_properties: schemaProperties,
      init: managers.length ? init : undefined,
    },
  }
}

async function readEvents(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      pending += value
      let boundary = /\r?\n\r?\n/.exec(pending)
      while (boundary) {
        const lines = pending.slice(0, boundary.index).split(/\r?\n/)
        pending = pending.slice(boundary.index + boundary[0].length)
        const event = lines.find((line) => line.startsWith('event:'))?.slice(6).trim()
        const data = lines.filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart()).join('\n')
        if (event && data) onEvent(event, JSON.parse(data))
        boundary = /\r?\n\r?\n/.exec(pending)
      }
    }
  } finally {
    reader.releaseLock()
  }
}

function FilePicker({ accept, fallback, files, onChange, onPreview, multiple }) {
  return (
    <Space direction="vertical">
      <Upload
        accept={accept} multiple={multiple} maxCount={multiple ? 128 : 1}
        fileList={files} beforeUpload={() => false}
        onChange={({ fileList }) => onChange(fileList)}
      >
        <Button icon={<UploadOutlined />}>选择文件</Button>
      </Upload>
      {fallback && files.length === 0 && (
        <span className="example-default">
          默认使用{' '}
          <Button type="link" className="example-file-preview" disabled={false} onClick={() => onPreview(fallback)}>
            {fallback.name}
          </Button>
        </span>
      )}
    </Space>
  )
}

export function Example({ guest = false, systemOptions = [], onSettled, onExpired }) {
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const useExampleFiles = Form.useWatch('use_example_files', form) ?? true
  const [inputFiles, setInputFiles] = useState([])
  const [skillFiles, setSkillFiles] = useState([])
  const [preview, setPreview] = useState(null)
  const [curl, setCurl] = useState(null)
  const [running, setRunning] = useState(false)
  const [status, setStatus] = useState('待运行')
  const [result, setResult] = useState({})
  const [error, setError] = useState('')
  const [events, setEvents] = useState([])
  const [eventsOpen, setEventsOpen] = useState(false)
  const active = useRef(null)
  const eventLog = useRef(null)
  const followEvents = useRef(true)

  const scrollToLatestEvent = useCallback(() => {
    const log = eventLog.current
    if (log && followEvents.current) log.scrollTop = log.scrollHeight
  }, [])

  useEffect(() => () => active.current?.abort(), [])
  useLayoutEffect(() => {
    if (eventsOpen) scrollToLatestEvent()
  }, [events, eventsOpen, scrollToLatestEvent])

  async function previewFile(file) {
    setPreview({ name: file.name, content: await file.text() })
  }

  async function previewCurl() {
    try {
      await form.validateFields(['user_id', 'prompt', 'timeout_minutes'])
      const values = form.getFieldsValue()
      const plan = buildTestPlan(values, inputFiles, skillFiles)
      const adminSystemId = guest ? undefined : values.system_id
      const script = buildCurlScript(plan, { origin: window.location.origin, adminSystemId })
      setCurl({
        script,
        highlightedScript: hljs.highlight(script, { language: 'bash' }).value,
        adminSystemId,
        exampleFiles: [...plan.inputFiles, plan.skillFile].filter((file) => file === briefing || file === skill),
        hasFiles: plan.inputFiles.length > 0 || Boolean(plan.skillFile),
      })
    } catch (err) {
      if (!err.errorFields) setCurl({ error: err.message })
    }
  }

  async function copyCurl() {
    try {
      await copyText(curl.script)
      message.success('命令已复制')
    } catch {
      message.error('复制命令失败，请选中命令后手动复制。')
    }
  }

  function getToken(systemId, secret, signal) {
    if (!guest) return fetchTestToken(systemId, signal)
    if (!secret) throw new Error('请输入该系统的 JWT 密钥。')
    return signTestToken(systemId, secret)
  }

  async function run(values) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    setRunning(true)
    setError('')
    setResult({})
    setEvents([])
    const { signal } = controller
    try {
      const plan = buildTestPlan(values, inputFiles, skillFiles)
      const { managers } = plan
      setStatus('正在获取系统授权')
      const token = await getToken(values.system_id, values.jwt_secret, signal)
      let runId
      let skillId
      if (plan.inputFiles.length) {
        setStatus('正在上传输入文件')
        const input = new FormData()
        plan.inputFiles.forEach((file) => input.append('files', file))
        const { run_id } = await (await harnessRequest(`${harnessUrl}${inputUploadPath}`, token, { body: input, signal })).json()
        runId = run_id
      }
      if (plan.skillFile) {
        setStatus('正在上传技能')
        const bundle = new FormData()
        bundle.append('file', plan.skillFile)
        const { skill_id } = await (await harnessRequest(`${harnessUrl}${skillUploadPath}`, token, { body: bundle, signal })).json()
        skillId = skill_id
      }
      setResult({ run_id: runId, skill_id: skillId, system_id: values.system_id })
      setStatus('正在启动运行')
      const response = await harnessRequest(harnessUrl, token, {
        json: { ...plan.payload, run_id: runId, skill_id: skillId },
        signal,
      })
      let terminal = false
      let eventNumber = 0
      await readEvents(response, (event, data) => {
        const entry = {
          number: ++eventNumber, time: eventTime.format(new Date()), event,
          payload: JSON.stringify(data, null, 2),
        }
        setEvents((current) => [...current.slice(1 - eventLimit), entry])
        switch (event) {
          case 'run.started':
            setResult((current) => ({ ...current, run_id: data.run_id }))
            break
          case 'sandbox.ready':
            setStatus(managers.length ? '正在准备沙箱依赖' : '模型运行中')
            break
          case 'dependencies.started':
            setStatus(`正在安装 ${data.manager} 依赖`)
            break
          case 'dependencies.completed':
            if (data.manager === managers.at(-1)) setStatus('模型运行中')
            break
          case 'output.structured': {
            const structured = JSON.stringify(JSON.parse(data.data), null, 2)
            setResult((current) => ({ ...current, structured }))
            break
          }
          case 'tool.completed':
            if (data.ok && data.name.startsWith('mcp_')) {
              setResult((current) => ({ ...current, mcpTool: data.name }))
            }
            break
          case 'output.file':
            setResult((current) => ({
              ...current, output_files: [...(current.output_files ?? []), { path: data.path, url: data.url }],
            }))
            break
          case 'content':
            setResult((current) => ({ ...current, content: data.content }))
            break
          case 'run.completed':
            terminal = true
            setStatus('已完成')
            break
          case 'run.error':
            terminal = true
            setStatus('失败')
            setError(data.reason ? `${data.code} · ${data.reason}` : data.code)
            break
          default:
            break
        }
      })
      if (!terminal) throw new Error('运行流在返回结果前断开。')
    } catch (err) {
      if (signal.aborted) setStatus('已取消')
      else if (err.status === 401 && onExpired) onExpired()
      else {
        setStatus('失败')
        setError(err.message)
      }
    } finally {
      active.current = null
      setRunning(false)
      onSettled?.()
    }
  }

  async function download({ path, url }) {
    try {
      const token = await getToken(result.system_id, form.getFieldValue('jwt_secret'))
      const response = await harnessRequest(url, token)
      downloadFile(await response.blob(), path.split('/').at(-1))
    } catch (err) {
      if (err.status === 401 && onExpired) onExpired()
      else setError(err.message)
    }
  }

  return (
    <div className="example-grid">
      <Form name="harness-test" form={form} layout="vertical" initialValues={defaults} disabled={running} onFinish={run}>
        {guest ? <>
          <Form.Item name="system_id" label="系统 ID" rules={[
            { required: true, message: '请输入已注册的系统 ID。' },
            { pattern: /^[a-z0-9][a-z0-9_-]{0,63}$/, message: '以小写字母或数字开头，最多 64 个字符。' },
          ]}>
            <Input placeholder="输入已注册的系统 ID" autoComplete="off" />
          </Form.Item>
          <Form.Item name="jwt_secret" label="JWT 密钥" rules={[
            { required: true, min: 32, max: 1024, message: '请输入 32–1024 个字符的系统 JWT 密钥。' },
          ]}>
            <Input.Password placeholder="输入该系统的 JWT 签名密钥" autoComplete="off" />
          </Form.Item>
        </> : (
          <Form.Item name="system_id" label="系统" rules={[{ required: true, message: '请选择系统。' }]}>
            <Select showSearch optionFilterProp="label" placeholder="选择已注册系统"
              notFoundContent={systemOptions.length ? '没有匹配的系统' : '请先在系统管理中添加系统'}
              options={systemOptions} />
          </Form.Item>
        )}
        <Form.Item name="user_id" label="用户 ID" rules={[{ required: true, whitespace: true, max: 128 }]}>
          <Input />
        </Form.Item>
        <Form.Item name="timeout_minutes" label="超时时间（分钟）" extra="留空时使用接口默认的 3 分钟。" rules={[
          { type: 'integer', min: 1, max: 60, message: '请输入 1–60 之间的整数分钟数。' },
        ]}>
          <InputNumber min={1} max={60} />
        </Form.Item>
        <Form.Item name="use_example_files" valuePropName="checked">
          <Checkbox>使用默认示例文件</Checkbox>
        </Form.Item>
        <div className="example-files">
          <Form.Item label="输入文件">
            <FilePicker multiple fallback={useExampleFiles ? briefing : null}
              files={inputFiles} onChange={setInputFiles} onPreview={previewFile} />
          </Form.Item>
          <Form.Item label="技能文件">
            <FilePicker accept=".md,.zip" fallback={useExampleFiles ? skill : null}
              files={skillFiles} onChange={setSkillFiles} onPreview={previewFile} />
          </Form.Item>
        </div>
        <fieldset className="example-dependencies">
          <legend>沙箱依赖</legend>
          <p className="example-default">每行一个包，可填写版本约束。依赖会在测试开始时预装。</p>
          <div className="example-dependency-fields">
            {dependencyFields.map(({ manager, label, example }) => (
              <Form.Item key={manager} name={['init', manager]} label={label}>
                <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} placeholder={example} spellCheck={false} />
              </Form.Item>
            ))}
          </div>
        </fieldset>
        <Form.Item name="prompt" label="任务提示词" rules={[{ required: true, whitespace: true }]}>
          <Input.TextArea autoSize={{ minRows: 3, maxRows: 6 }} />
        </Form.Item>
        <Form.Item name="output_files" label="输出文件路径">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} placeholder="每行一个工作区相对路径，可留空" />
        </Form.Item>
        <Form.Item name="mcp" label="MCP JSON">
          <Input.TextArea className="example-json" rows={6} spellCheck={false} />
        </Form.Item>
        <Form.Item name="schema_properties" label="输出字段定义（JSON Schema properties）">
          <Input.TextArea className="example-json" rows={8} spellCheck={false} />
        </Form.Item>
        <div className="example-actions">
          <Space>
            <Button type="primary" htmlType="submit" icon={<PlayCircleOutlined />}
              loading={running} disabled={running || (!guest && !systemOptions.length)}>运行测试</Button>
            {running && <Button disabled={false} onClick={() => active.current?.abort()}>取消运行</Button>}
          </Space>
          <Space wrap>
            <Button type="link" size="small" disabled={false} onClick={previewCurl}>查看命令</Button>
            <Button type="link" size="small" disabled={false} href={apiGuideUrl}
              download="api-integration.md" icon={<DownloadOutlined />}>下载接口接入指南</Button>
          </Space>
        </div>
      </Form>
      <Card size="small" title="测试结果" extra={
        <Space size={8}>
          <Button size="small" type="link" onClick={() => {
            followEvents.current = true
            setEventsOpen(true)
          }}>实时事件流</Button>
          <Tag color={running ? 'processing' : undefined}>{status}</Tag>
        </Space>
      }>
        <Space direction="vertical" size="middle" className="example-result">
          {error && <Alert type="error" message={error} showIcon />}
          {result.run_id && <div>Run ID <code>{result.run_id}</code></div>}
          {result.skill_id && <div>技能 ID <code>{result.skill_id}</code></div>}
          {result.mcpTool && <div>MCP 工具 <code>{result.mcpTool}</code></div>}
          <section>
            <h3>输出文件</h3>
            {result.output_files?.length ? <Space wrap>{result.output_files.map((file) => (
              <Button key={file.path} icon={<DownloadOutlined />} onClick={() => download(file)}>
                {file.path}
              </Button>
            ))}</Space> : <span className="example-default">暂无输出文件</span>}
          </section>
          <section>
            <h3>结构化输出</h3>
            {result.structured != null ? <pre>{result.structured}</pre> : (
              <span className="example-default">{running ? '等待模型提交 JSON…' : '暂无结构化数据'}</span>
            )}
          </section>
          {result.content != null && <section><h3>最后正文</h3><pre>{result.content}</pre></section>}
        </Space>
      </Card>
      <Drawer open={curl !== null} onClose={() => setCurl(null)} title="cURL 命令 · Bash" width={760}
        extra={curl?.script && <Button size="small" icon={<CopyOutlined />} onClick={copyCurl}>复制命令</Button>}>
        {curl?.error && <Alert type="error" showIcon message={curl.error} />}
        {curl?.script && <>
          <p>将已签发的系统令牌设为 <code>HARNESS_JWT</code> 环境变量后执行。
            {curl.adminSystemId && <>也可将管理员会话 Cookie 的值设为 <code>XLAUNCH_ADMIN_COOKIE</code> 来获取测试令牌。</>}
          </p>
          {(curl.hasFiles || curl.adminSystemId) && <p>上传文件或通过管理员会话获取令牌时需要 <code>jq</code>。</p>}
          {curl.hasFiles && <p>将上传文件放在当前目录，文件名与命令保持一致。</p>}
          {curl.exampleFiles.length > 0 && (
            <Space wrap>{curl.exampleFiles.map((file) => (
              <Button key={file.name} icon={<DownloadOutlined />} onClick={() => downloadFile(file, file.name)}>
                {file.name}
              </Button>
            ))}</Space>
          )}
          <pre className="example-curl"><code className="language-bash"
            dangerouslySetInnerHTML={{ __html: curl.highlightedScript }} /></pre>
        </>}
      </Drawer>
      <Drawer open={eventsOpen} onClose={() => setEventsOpen(false)} title="实时事件流" width={520}
        styles={{ body: { padding: 0, overflow: 'hidden' } }}
        afterOpenChange={(open) => { if (open) scrollToLatestEvent() }}>
        <div className="example-event-log" ref={eventLog} onScroll={({ currentTarget: log }) => {
          followEvents.current = log.scrollHeight - log.clientHeight - log.scrollTop <= 2
        }}>
          {events.length === 0 && (
            <span className="example-default">{running ? '等待服务端事件…' : '暂无事件，运行测试后可在这里查看'}</span>
          )}
          {events[0]?.number > 1 && <p className="example-default">显示最近 {eventLimit} 条事件</p>}
          {events.map(({ number, time, event, payload }) => (
            <details key={number} className="run-event">
              <summary><code>{event}</code><time>{time}</time></summary>
              <pre>{payload}</pre>
            </details>
          ))}
        </div>
      </Drawer>
      <Modal open={preview !== null} onCancel={() => setPreview(null)} title={preview?.name} footer={null} centered>
        <pre>{preview?.content}</pre>
      </Modal>
    </div>
  )
}
