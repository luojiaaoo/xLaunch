import { useCallback, useEffect, useState } from 'react'
import {
  App, Alert, Button, Card, Descriptions, Drawer, Empty, Form, Input, Modal,
  Select, Space, Spin, Table, Tabs, Tag,
} from 'antd'
import {
  ApiOutlined, CopyOutlined, DownloadOutlined, ExperimentOutlined, EyeInvisibleOutlined,
  EyeOutlined, HistoryOutlined, LogoutOutlined, PlusOutlined, ReloadOutlined, RocketOutlined,
} from '@ant-design/icons'
import { downloadUrl, request } from './api'
import { copyText } from './clipboard'
import { downloadFile } from './download'
import { Example } from './Example'

const statuses = {
  running: { label: '运行中', color: 'processing' },
  completed: { label: '已完成', color: 'success' },
  failed: { label: '失败', color: 'error' },
  cancelled: { label: '已取消', color: 'default' },
}
const statusOptions = Object.entries(statuses).map(([value, { label }]) => ({ value, label }))
const dateFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
const emptyPage = { items: [], total: 0 }

function formatDuration(duration) {
  if (duration == null) return '—'
  if (duration < 1) return '<1 秒'
  const seconds = Math.floor(duration)
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  if (hours) return `${hours} 小时 ${minutes} 分 ${seconds % 60} 秒`
  if (minutes) return `${minutes} 分 ${seconds % 60} 秒`
  return `${seconds} 秒`
}

function StatusTag({ status }) {
  const { label, color } = statuses[status]
  return <Tag color={color}>{label}</Tag>
}

function SystemSecret({ systemId, onError }) {
  const { message } = App.useApp()
  const [secret, setSecret] = useState(null)
  const [busy, setBusy] = useState(null)
  const visible = secret !== null

  async function act(action) {
    if (action === 'show' && visible) {
      setSecret(null)
      return
    }
    setBusy(action)
    try {
      const value = secret ?? (await request(`/systems/${systemId}/secret`)).jwt_secret
      if (action === 'show') setSecret(value)
      else {
        await copyText(value)
        message.success('JWT 密钥已复制')
      }
    } catch (err) {
      onError(err)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="system-secret">
      <code>{secret ?? '********'}</code>
      <Space size={4}>
        <Button type="text" size="small" icon={visible ? <EyeInvisibleOutlined /> : <EyeOutlined />}
          aria-label={visible ? '隐藏 JWT 密钥' : '显示 JWT 密钥'}
          title={visible ? '隐藏 JWT 密钥' : '显示 JWT 密钥'}
          loading={busy === 'show'} disabled={busy === 'copy'} onClick={() => act('show')} />
        <Button type="text" size="small" icon={<CopyOutlined />} aria-label="复制 JWT 密钥"
          title="复制 JWT 密钥" loading={busy === 'copy'} disabled={busy === 'show'} onClick={() => act('copy')} />
      </Space>
    </div>
  )
}

function CredentialDialog({ mode, open, onClose, onSubmit, onExpired, onEnterTest }) {
  const [form] = Form.useForm()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const isLogin = mode === 'login'

  function generateSecret() {
    const bytes = crypto.getRandomValues(new Uint8Array(32))
    const secret = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
    form.setFieldValue('jwt_secret', secret)
  }

  async function submit(values) {
    setError('')
    setBusy(true)
    try {
      await request(isLogin ? '/login' : '/systems', { body: values })
      form.resetFields()
      onSubmit()
    } catch (err) {
      if (!isLogin && err.status === 401) onExpired()
      else if (isLogin && err.status === 401) setError('账号或密码错误。')
      else if (err.status === 409) setError('系统 ID 已存在。')
      else setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open={open} centered title={isLogin ? '管理台登录' : '添加系统'}
      closable={!isLogin && !busy} maskClosable={false} keyboard={!isLogin && !busy}
      onCancel={onClose} footer={null} width={420}
      afterClose={() => { form.resetFields(); setError('') }}
    >
      <Form form={form} layout="vertical" onFinish={submit} className="dialog-form">
        {error && <Alert type="error" showIcon message={error} className="form-error" />}
        {isLogin ? <>
          <Form.Item name="username" label="账号" rules={[{ required: true, max: 128 }]}>
            <Input autoComplete="username" autoFocus />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true, max: 1024 }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
        </> : <>
          <Form.Item name="name" label="系统名称" rules={[{ required: true, whitespace: true, max: 128 }]}>
            <Input autoFocus />
          </Form.Item>
          <Form.Item name="system_id" label="系统 ID" rules={[
            { required: true },
            { pattern: /^[a-z0-9][a-z0-9_-]{0,63}$/, message: '以小写字母或数字开头，最多 64 个字符。' },
            { pattern: /^(?!(?:con|prn|aux|nul|com[0-9]|lpt[0-9])$)/, message: '请使用非保留的目录名。' },
          ]}>
            <Input placeholder="例如 billing" autoComplete="off" />
          </Form.Item>
          <Form.Item label="JWT 密钥" htmlFor="system-jwt-secret" required>
            <Space.Compact block>
              <Form.Item name="jwt_secret" rules={[{ required: true, min: 32, max: 1024 }]} noStyle>
                <Input.Password id="system-jwt-secret" placeholder="至少 32 个字符的随机密钥" autoComplete="new-password" />
              </Form.Item>
              <Button htmlType="button" onClick={generateSecret} disabled={busy}>自动生成</Button>
            </Space.Compact>
          </Form.Item>
        </>}
        <Button type="primary" htmlType="submit" loading={busy} block>
          {isLogin ? '登录' : '保存系统'}
        </Button>
        {isLogin && (
          <Button className="login-test-button" block disabled={busy} icon={<ExperimentOutlined />} onClick={onEnterTest}>
            进入测试页
          </Button>
        )}
      </Form>
    </Modal>
  )
}

function JsonBlock({ value }) {
  if (value == null) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无数据" />
  try {
    return <pre>{JSON.stringify(JSON.parse(value), null, 2)}</pre>
  } catch {
    return <pre>{value}</pre>
  }
}

function FileLinks({ id, type, files }) {
  if (!files.length) return '—'
  return (
    <Space wrap>
      {files.map((filename) => (
        <Button key={filename} icon={<DownloadOutlined />} size="small" href={downloadUrl(id, type, filename)} download>
          {filename}
        </Button>
      ))}
    </Space>
  )
}

function RunEventEntry({ entry }) {
  const [open, setOpen] = useState(false)

  return (
    <details className="run-event" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <code>{entry.event}</code>
        <time dateTime={entry.created_at} title={entry.created_at}>
          {dateFormat.format(new Date(entry.created_at))}
        </time>
      </summary>
      {open && <pre>{JSON.stringify(entry.data, null, 2)}</pre>}
    </details>
  )
}

function RunEvents({ recordId, runId, onError }) {
  const [events, setEvents] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    request(`/runs/${recordId}/events`, { signal: controller.signal })
      .then(setEvents)
      .catch((err) => {
        if (controller.signal.aborted) return
        if (err.status === 401) onError(err)
        else setError(err.message)
      })
    return () => controller.abort()
  }, [recordId, onError])

  function downloadEvents() {
    const log = new Blob([JSON.stringify(events, null, 2)], { type: 'application/json' })
    downloadFile(log, `run-${runId}-${recordId}-events.json`)
  }

  if (error) return <Alert type="error" showIcon message={error} />
  if (events == null) return <Spin className="loading" />
  if (!events.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无已保存的事件" />
  return (
    <>
      <div className="run-events-actions">
        <Button type="text" size="small" icon={<DownloadOutlined />} onClick={downloadEvents}>下载日志</Button>
      </div>
      {events.map((entry) => <RunEventEntry key={entry.id} entry={entry} />)}
    </>
  )
}

function RunDetails({ recordId, systems, onClose, onError }) {
  const [detail, setDetail] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!recordId) return
    const controller = new AbortController()
    setDetail(null)
    setError('')
    request(`/runs/${recordId}`, { signal: controller.signal })
      .then(setDetail)
      .catch((err) => {
        if (controller.signal.aborted) return
        if (err.status === 401) onError(err)
        else setError(err.message)
      })
    return () => controller.abort()
  }, [recordId, onError])

  return (
    <Drawer open={Boolean(recordId)} onClose={onClose} title="调用详情" width={760}>
      {error ? <Alert type="error" showIcon message={error} /> : detail?.id === recordId && detail ? (
        <>
          <Descriptions bordered size="small" column={1} items={[
            { label: 'Run ID', children: <code>{detail.run_id}</code> },
            { label: '系统', children: systems.get(detail.system_id) ?? detail.system_id },
            { label: '用户 ID', children: detail.user_id ?? '—' },
            { label: '调用时间', children: dateFormat.format(new Date(detail.created_at)) },
            { label: '运行状态', children: <><StatusTag status={detail.status} />{detail.error}</> },
            ...(detail.status === 'failed' ? [{
              label: '错误原因', children: detail.error_reason ?? '该记录未保存失败原因，可按 Run ID 查询服务端日志。',
            }] : []),
            { label: '技能包', children: detail.skill_id ? (
              <Button size="small" icon={<DownloadOutlined />} href={downloadUrl(detail.id, 'skill')} download>
                {detail.skill_id}
              </Button>
            ) : '—' },
            { label: '输入文件', children: <FileLinks id={detail.id} type="input" files={detail.input_files} /> },
            { label: '输出文件', children: <FileLinks id={detail.id} type="output" files={detail.output_files} /> },
          ]} />
          <Tabs items={[
            ...(detail.error_traceback ? [{
              key: 'traceback', label: '异常栈', children: <pre>{detail.error_traceback}</pre>,
            }] : []),
            { key: 'input', label: '输入', children: <JsonBlock value={detail.input_json} /> },
            { key: 'mcp', label: 'MCP', children: <JsonBlock value={detail.mcp_json} /> },
            { key: 'output', label: '结构化输出', children: <JsonBlock value={detail.structured_output} /> },
            {
              key: 'content', label: '最后正文',
              children: detail.content == null
                ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无正文" />
                : <pre>{detail.content}</pre>,
            },
            {
              key: 'events', label: '事件流', destroyOnHidden: true,
              children: <RunEvents recordId={detail.id} runId={detail.run_id} onError={onError} />,
            },
          ]} />
        </>
      ) : <Spin className="loading" />}
    </Drawer>
  )
}

export function Console() {
  const { message } = App.useApp()
  const [session, setSession] = useState('checking')
  const [systems, setSystems] = useState([])
  const [runs, setRuns] = useState(emptyPage)
  const [filters, setFilters] = useState({})
  const [page, setPage] = useState({ page: 1, page_size: 20 })
  const [version, setVersion] = useState(0)
  const [loading, setLoading] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [recordId, setRecordId] = useState(null)
  const [form] = Form.useForm()
  const signedIn = session === 'ready'

  const endSession = useCallback(() => {
    setSession('login')
    setSystems([])
    setRuns(emptyPage)
    setRecordId(null)
    setCreateOpen(false)
    setPage({ page: 1, page_size: 20 })
    setFilters({})
  }, [])

  const onError = useCallback((err) => {
    if (err.status === 401) endSession()
    else message.error(err.message)
  }, [endSession, message])

  useEffect(() => {
    const controller = new AbortController()
    request('/session', { signal: controller.signal }).then(() => setSession('ready')).catch((err) => {
      if (controller.signal.aborted) return
      setSession('login')
      if (err.status !== 401) message.error(err.message)
    })
    return () => controller.abort()
  }, [message])

  useEffect(() => {
    if (!signedIn) return
    const controller = new AbortController()
    request('/systems', { signal: controller.signal }).then(setSystems).catch((err) => {
      if (!controller.signal.aborted) onError(err)
    })
    return () => controller.abort()
  }, [signedIn, version, onError])

  useEffect(() => {
    if (!signedIn) return
    const controller = new AbortController()
    const params = new URLSearchParams(page)
    Object.entries(filters).forEach(([key, value]) => {
      if (value) params.set(key, value)
    })
    setLoading(true)
    request(`/runs?${params}`, { signal: controller.signal }).then(setRuns).catch((err) => {
      if (!controller.signal.aborted) onError(err)
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    return () => controller.abort()
  }, [signedIn, filters, page, version, onError])

  const names = new Map(systems.map(({ system_id, name }) => [system_id, name]))
  const systemOptions = systems.map(({ system_id, name }) => ({ value: system_id, label: `${name} (${system_id})` }))
  const refresh = () => setVersion((current) => current + 1)
  function applyFilters(values) {
    setFilters({ ...values, user_id: values.user_id?.trim() })
    setPage((current) => ({ ...current, page: 1 }))
  }

  const runColumns = [
    { title: '系统', dataIndex: 'system_id', render: (id) => names.get(id) ?? id, width: 170, ellipsis: true },
    { title: 'Run ID', dataIndex: 'run_id', render: (id) => <code>{id}</code>, width: 310, ellipsis: true },
    { title: '用户 ID', dataIndex: 'user_id', render: (id) => id ?? '—', width: 150, ellipsis: true },
    { title: '调用时间', dataIndex: 'created_at', render: (date) => dateFormat.format(new Date(date)), width: 180 },
    { title: '持续时间', dataIndex: 'duration_seconds', render: formatDuration, width: 130 },
    { title: '运行状态', dataIndex: 'status', render: (status) => <StatusTag status={status} />, width: 100 },
    { title: '操作', key: 'details', width: 75, render: (_, row) => (
      <Button type="link" size="small" onClick={() => setRecordId(row.id)}>详情</Button>
    ) },
  ]

  return (
    <>
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark"><RocketOutlined /></span>
          <span>xLaunch <span className="brand-product">Harness</span></span>
        </div>
        {signedIn && <Button ghost icon={<LogoutOutlined />} onClick={() => {
          request('/logout', { method: 'POST' }).then(endSession).catch(onError)
        }}>退出登录</Button>}
        {session === 'test' && <Button ghost onClick={() => setSession('login')}>返回登录</Button>}
      </header>
      {session === 'checking' && <Spin className="loading" />}
      {session === 'test' && (
        <main className="workspace">
          <h1>Harness 测试案例</h1>
          <Card className="panel"><Example guest /></Card>
        </main>
      )}
      {signedIn && (
        <main className="workspace">
          <h1>Harness 管理台</h1>
          <Card className="panel">
            <Tabs items={[
              {
                key: 'runs', label: <><HistoryOutlined /> 调用历史</>,
                children: <>
                  <Form form={form} layout="inline" onFinish={applyFilters} className="filters">
                    <Form.Item name="system_id" label="系统">
                      <Select allowClear placeholder="全部系统" className="filter-select" options={systemOptions} />
                    </Form.Item>
                    <Form.Item name="user_id" label="用户 ID">
                      <Input allowClear maxLength={128} placeholder="输入用户 ID" />
                    </Form.Item>
                    <Form.Item name="status" label="状态">
                      <Select allowClear placeholder="全部状态" className="status-select" options={statusOptions} />
                    </Form.Item>
                    <Space wrap>
                      <Button type="primary" htmlType="submit">筛选</Button>
                      <Button onClick={() => { form.resetFields(); applyFilters({}) }}>清除</Button>
                      <Button icon={<ReloadOutlined />} onClick={refresh}>刷新</Button>
                    </Space>
                  </Form>
                  <Table rowKey="id" columns={runColumns} dataSource={runs.items} loading={loading} scroll={{ x: 1115 }}
                    pagination={{
                      current: page.page, pageSize: page.page_size, total: runs.total,
                      showSizeChanger: true, showTotal: (total) => `共 ${total} 条调用`,
                      onChange: (number, size) => setPage({ page: number, page_size: size }),
                    }}
                    locale={{ emptyText: '暂无调用记录' }}
                  />
                </>,
              },
              {
                key: 'systems', label: <><ApiOutlined /> 系统管理</>, destroyOnHidden: true,
                children: <>
                  <div className="table-actions">
                    <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>添加系统</Button>
                  </div>
                  <Table rowKey="system_id" dataSource={systems} pagination={false} columns={[
                    { title: '系统名称', dataIndex: 'name' },
                    { title: '系统 ID', dataIndex: 'system_id', render: (id) => <code>{id}</code> },
                    { title: 'JWT 密钥', key: 'secret', width: '30%', render: (_, { system_id }) => (
                      <SystemSecret systemId={system_id} onError={onError} />
                    ) },
                  ]} locale={{ emptyText: '暂无接入系统' }} />
                </>,
              },
              {
                key: 'example', label: <><ExperimentOutlined /> 测试案例</>,
                children: <Example systemOptions={systemOptions} onSettled={refresh} onExpired={endSession} />,
              },
            ]} />
          </Card>
          <CredentialDialog mode="create" open={createOpen} onClose={() => setCreateOpen(false)}
            onExpired={endSession} onSubmit={() => { setCreateOpen(false); refresh(); message.success('系统已添加') }} />
          <RunDetails recordId={recordId} systems={names} onClose={() => setRecordId(null)} onError={onError} />
        </main>
      )}
      <CredentialDialog mode="login" open={session === 'login'} onSubmit={() => setSession('ready')}
        onEnterTest={() => setSession('test')} />
    </>
  )
}
