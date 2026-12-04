import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Checkbox, Drawer, Form, Input, Modal, Select, Space, Tag, Upload } from 'antd'
import { DownloadOutlined, PlayCircleOutlined, UploadOutlined } from '@ant-design/icons'
import { encodePath, outputPath, request } from './api'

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
  use_example_files: true,
  output_paths: [leaderboardPath, summaryPath].join('\n'),
  prompt: '读取上传的任务附件并参考技能说明。调用 XSCT MCP 的 get_leaderboard 查询大模型榜单。'
    + '根据输出 JSON Schema 调用 output_structured_data，提交来源、排名、模型名称和分数，缺失分数填 null。'
    + '在指定的输出文件中分别写入前五名明细和榜单摘要，通过 output_file 逐个提交。最后用有序列表简述实际处理步骤。',
  mcp: JSON.stringify({ xsct: { type: 'streamable-http', url: 'https://xsct.ai/mcp' } }, null, 2),
  schema: JSON.stringify({
    source: { type: 'string' },
    models: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          rank: { type: 'integer' },
          name: { type: 'string' },
          score: { type: ['number', 'null'] },
        },
      },
    },
  }, null, 2),
}

async function harnessRequest(path, token, { json, body, signal } = {}) {
  const headers = { Authorization: `Bearer ${token}` }
  if (json) headers['Content-Type'] = 'application/json'
  const response = await fetch(`/api/harness${path}`, {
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
  const { token } = await request(`/systems/${systemId}/test-token`, { method: 'POST', signal })
  return token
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

export function Example({ systemOptions, onSettled, onExpired }) {
  const [form] = Form.useForm()
  const useExampleFiles = Form.useWatch('use_example_files', form) ?? true
  const [inputFiles, setInputFiles] = useState([])
  const [skillFiles, setSkillFiles] = useState([])
  const [preview, setPreview] = useState(null)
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

  async function run(values) {
    const controller = new AbortController()
    active.current = controller
    setRunning(true)
    setError('')
    setResult({})
    setEvents([])
    const { signal } = controller
    try {
      const mcp = values.mcp?.trim() ? JSON.parse(values.mcp) : undefined
      const schema = values.schema?.trim() ? JSON.parse(values.schema) : undefined
      const outputPaths = values.output_paths?.split(/\r?\n/).map((path) => path.trim()).filter(Boolean)
      const init = {}
      for (const { manager } of dependencyFields) {
        const packages = values.init?.[manager]?.split(/\r?\n/).map((name) => name.trim()).filter(Boolean)
        if (packages?.length) init[manager] = packages
      }
      const managers = Object.keys(init)
      const selectedInputs = inputFiles.length ? inputFiles.map((file) => file.originFileObj ?? file)
        : values.use_example_files ? [briefing] : []
      const selectedSkill = skillFiles[0]?.originFileObj ?? skillFiles[0] ?? (values.use_example_files ? skill : null)
      setStatus('正在获取系统授权')
      const token = await fetchTestToken(values.system_id, signal)
      let runId
      let skillId
      if (selectedInputs.length) {
        setStatus('正在上传输入文件')
        const input = new FormData()
        selectedInputs.forEach((file) => input.append('files', file))
        const { run_id } = await (await harnessRequest('/input', token, { body: input, signal })).json()
        runId = run_id
      }
      if (selectedSkill) {
        setStatus('正在上传技能')
        const bundle = new FormData()
        bundle.append('file', selectedSkill)
        const { skill_id } = await (await harnessRequest('/skill', token, { body: bundle, signal })).json()
        skillId = skill_id
      }
      setResult({ run_id: runId, skill_id: skillId, system_id: values.system_id })
      setStatus('正在启动运行')
      const response = await harnessRequest('', token, {
        json: {
          run_id: runId, skill_id: skillId, mcp, schema,
          user_id: values.user_id.trim(),
          prompt: values.prompt,
          output_paths: outputPaths?.length ? outputPaths : undefined,
          init: managers.length ? init : undefined,
        },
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
              ...current, output_files: [...(current.output_files ?? []), data.reference],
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
            setError(data.code)
            break
          default:
            break
        }
      })
      if (!terminal) throw new Error('运行流在返回结果前断开。')
    } catch (err) {
      if (signal.aborted) setStatus('已取消')
      else if (err.status === 401) onExpired()
      else {
        setStatus('失败')
        setError(err.message)
      }
    } finally {
      active.current = null
      setRunning(false)
      onSettled()
    }
  }

  async function download(reference) {
    try {
      const path = `/output/${result.run_id}/${encodePath(reference)}`
      const token = await fetchTestToken(result.system_id)
      const response = await harnessRequest(path, token)
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = outputPath(reference).split('/').at(-1)
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (err) {
      if (err.status === 401) onExpired()
      else setError(err.message)
    }
  }

  return (
    <div className="example-grid">
      <Form name="harness-test" form={form} layout="vertical" initialValues={defaults} disabled={running} onFinish={run}>
        <Form.Item name="system_id" label="系统" rules={[{ required: true, message: '请选择系统。' }]}>
          <Select showSearch optionFilterProp="label" placeholder="选择已注册系统"
            notFoundContent={systemOptions.length ? '没有匹配的系统' : '请先在系统管理中添加系统'}
            options={systemOptions} />
        </Form.Item>
        <Form.Item name="user_id" label="用户 ID" rules={[{ required: true, whitespace: true, max: 128 }]}>
          <Input />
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
        <Form.Item name="output_paths" label="输出文件路径">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} placeholder="每行一个工作区相对路径，可留空" />
        </Form.Item>
        <Form.Item name="mcp" label="MCP JSON">
          <Input.TextArea className="example-json" rows={6} spellCheck={false} />
        </Form.Item>
        <Form.Item name="schema" label="输出字段定义（JSON Schema properties）">
          <Input.TextArea className="example-json" rows={8} spellCheck={false} />
        </Form.Item>
        <Space>
          <Button type="primary" htmlType="submit" icon={<PlayCircleOutlined />}
            loading={running} disabled={!systemOptions.length}>运行测试</Button>
          {running && <Button disabled={false} onClick={() => active.current?.abort()}>取消运行</Button>}
        </Space>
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
            {result.output_files?.length ? <Space wrap>{result.output_files.map((reference) => (
              <Button key={reference} icon={<DownloadOutlined />} onClick={() => download(reference)}>
                {outputPath(reference)}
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
            <details key={number} className="example-event">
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
