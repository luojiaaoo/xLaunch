import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Form, Input, Modal, Select, Space, Tag, Upload } from 'antd'
import { DownloadOutlined, PlayCircleOutlined, UploadOutlined } from '@ant-design/icons'
import { request } from './api'

const leaderboardPath = 'leaderboard.md'
const summaryPath = 'leaderboard-summary.md'
const archivePaths = [leaderboardPath, summaryPath]

const briefing = new File([
  '任务：查询 XSCT 的最新大模型榜单。使用 MCP 的实时数据，选取可核实的前五名并标注榜单来源。',
], 'briefing.txt', { type: 'text/plain' })

const skill = new File([
  '---\nname: leaderboard-report\ndescription: 根据 MCP 榜单编写并归档大模型排名报告\n---\n',
  '先读取上传的任务附件，再调用榜单 MCP 工具。\n',
  `在 ${leaderboardPath} 中用表格记录前五名的排名、模型名称和可用分数，并附上来源。\n`,
  `在 ${summaryPath} 中概述榜首、主要发现和数据缺失情况，并附上来源。\n`,
  '调用 output_structured_data 提交来源和排名，核对 JSON 与两份 Markdown 的内容一致。\n',
  `通过一次 archive_files 调用将 ${leaderboardPath} 和 ${summaryPath} 打包为 leaderboard.zip。\n`,
], 'SKILL.md', { type: 'text/markdown' })

const defaults = {
  user_id: 'leaderboard-demo',
  prompt: '读取上传的任务附件并参考技能说明。调用 XSCT MCP 的 get_leaderboard 查询大模型榜单。'
    + '根据输出 JSON Schema 调用 output_structured_data，提交来源、排名、模型名称和分数，缺失分数填 null。'
    + `生成 ${leaderboardPath}（前五名明细）和 ${summaryPath}（榜单摘要），`
    + '使用一次 archive_files 调用将两份文件打包为 leaderboard.zip。最后用几句话汇报结果。',
  mcp: JSON.stringify({ xsct: { type: 'streamable-http', url: 'https://xsct.ai/mcp' } }, null, 2),
  schema: JSON.stringify({
    type: 'object',
    properties: {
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
          required: ['rank', 'name', 'score'],
          additionalProperties: false,
        },
      },
    },
    required: ['source', 'models'],
    additionalProperties: false,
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
      {files.length === 0 && (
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
  const [inputFiles, setInputFiles] = useState([])
  const [skillFiles, setSkillFiles] = useState([])
  const [preview, setPreview] = useState(null)
  const [running, setRunning] = useState(false)
  const [status, setStatus] = useState('待运行')
  const [result, setResult] = useState({})
  const [error, setError] = useState('')
  const active = useRef(null)

  useEffect(() => () => active.current?.abort(), [])

  async function previewFile(file) {
    setPreview({ name: file.name, content: await file.text() })
  }

  async function run(values) {
    const controller = new AbortController()
    active.current = controller
    setRunning(true)
    setError('')
    setResult({})
    const { signal } = controller
    try {
      const mcp = JSON.parse(values.mcp)
      const schema = JSON.parse(values.schema)
      const input = new FormData()
      const selectedInputs = inputFiles.length ? inputFiles.map((file) => file.originFileObj ?? file) : [briefing]
      selectedInputs.forEach((file) => input.append('files', file))
      setStatus('正在获取系统授权')
      const token = await fetchTestToken(values.system_id, signal)
      setStatus('正在上传输入文件')
      const { run_id } = await (await harnessRequest('/input', token, { body: input, signal })).json()
      setStatus('正在上传技能')
      const bundle = new FormData()
      const selectedSkill = skillFiles[0]?.originFileObj ?? skillFiles[0] ?? skill
      bundle.append('file', selectedSkill)
      const { skill_id } = await (await harnessRequest('/skills', token, { body: bundle, signal })).json()
      setResult({ run_id, skill_id, system_id: values.system_id })
      setStatus('正在启动运行')
      const response = await harnessRequest('', token, {
        json: {
          run_id, skill_id, mcp, schema,
          user_id: values.user_id.trim(),
          prompt: values.prompt,
          archive_paths: archivePaths,
        },
        signal,
      })
      let terminal = false
      await readEvents(response, (event, data) => {
        switch (event) {
          case 'sandbox.ready':
            setStatus('模型运行中')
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
          case 'archive.ready':
            setResult((current) => ({
              ...current, archives: [...(current.archives ?? []), data.filename],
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

  async function download(filename) {
    try {
      const path = `/archives/${result.run_id}/${encodeURIComponent(filename)}`
      const token = await fetchTestToken(result.system_id)
      const response = await harnessRequest(path, token)
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = filename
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
        <div className="example-files">
          <Form.Item label="输入文件">
            <FilePicker multiple fallback={briefing} files={inputFiles} onChange={setInputFiles} onPreview={previewFile} />
          </Form.Item>
          <Form.Item label="技能文件">
            <FilePicker accept=".md,.zip" fallback={skill} files={skillFiles} onChange={setSkillFiles} onPreview={previewFile} />
          </Form.Item>
        </div>
        <Form.Item name="prompt" label="任务提示词" rules={[{ required: true, whitespace: true }]}>
          <Input.TextArea autoSize={{ minRows: 3, maxRows: 6 }} />
        </Form.Item>
        <Form.Item name="mcp" label="MCP JSON" rules={[{ required: true }]}>
          <Input.TextArea className="example-json" rows={6} spellCheck={false} />
        </Form.Item>
        <Form.Item name="schema" label="输出 JSON Schema" rules={[{ required: true }]}>
          <Input.TextArea className="example-json" rows={8} spellCheck={false} />
        </Form.Item>
        <Space>
          <Button type="primary" htmlType="submit" icon={<PlayCircleOutlined />}
            loading={running} disabled={!systemOptions.length}>运行测试</Button>
          {running && <Button disabled={false} onClick={() => active.current?.abort()}>取消运行</Button>}
        </Space>
      </Form>
      <Card size="small" title="测试结果" extra={<Tag color={running ? 'processing' : undefined}>{status}</Tag>}>
        <Space direction="vertical" size="middle" className="example-result">
          {error && <Alert type="error" message={error} showIcon />}
          {result.run_id && <div>Run ID <code>{result.run_id}</code></div>}
          {result.skill_id && <div>技能 ID <code>{result.skill_id}</code></div>}
          {result.mcpTool && <div>MCP 工具 <code>{result.mcpTool}</code></div>}
          <section>
            <h3>归档文件</h3>
            <ul className="example-archive-files">
              {archivePaths.map((path) => <li key={path}><code>{path}</code></li>)}
            </ul>
            {result.archives?.length ? <Space wrap>{result.archives.map((filename) => (
              <Button key={filename} icon={<DownloadOutlined />} onClick={() => download(filename)}>{filename}</Button>
            ))}</Space> : <span className="example-default">两份文件将打包为 ZIP</span>}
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
      <Modal open={preview !== null} onCancel={() => setPreview(null)} title={preview?.name} footer={null} centered>
        <pre>{preview?.content}</pre>
      </Modal>
    </div>
  )
}
