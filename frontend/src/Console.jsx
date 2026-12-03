import { useCallback, useEffect, useState } from 'react'
import {
  App, Alert, Button, Card, Descriptions, Drawer, Empty, Form, Input, Modal,
  Select, Space, Spin, Table, Tabs, Tag,
} from 'antd'
import {
  ApiOutlined, DownloadOutlined, ExperimentOutlined, HistoryOutlined, LogoutOutlined,
  PlusOutlined, ReloadOutlined, RocketOutlined,
} from '@ant-design/icons'
import { downloadUrl, request } from './api'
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

function StatusTag({ status }) {
  const { label, color } = statuses[status]
  return <Tag color={color}>{label}</Tag>
}

function CredentialDialog({ mode, open, onClose, onSubmit, onExpired }) {
  const [form] = Form.useForm()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const isLogin = mode === 'login'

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
          <Form.Item name="jwt_secret" label="JWT 密钥" rules={[{ required: true, min: 32, max: 1024 }]}>
            <Input.Password placeholder="至少 32 个字符的随机密钥" autoComplete="new-password" />
          </Form.Item>
        </>}
        <Button type="primary" htmlType="submit" loading={busy} block>
          {isLogin ? '登录' : '保存系统'}
        </Button>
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
            { label: '技能包', children: detail.skill_id ? (
              <Button size="small" icon={<DownloadOutlined />} href={downloadUrl(detail.id, 'skill')} download>
                {detail.skill_id}
              </Button>
            ) : '—' },
            { label: '输入文件', children: <FileLinks id={detail.id} type="input" files={[...detail.input_files, ...detail.inline_files]} /> },
            { label: '归档文件', children: <FileLinks id={detail.id} type="archives" files={detail.archives} /> },
          ]} />
          <Tabs items={[
            { key: 'input', label: '输入', children: <JsonBlock value={detail.input_json} /> },
            { key: 'mcp', label: 'MCP', children: <JsonBlock value={detail.mcp_json} /> },
            { key: 'output', label: '结构化输出', children: <JsonBlock value={detail.structured_output} /> },
            {
              key: 'content', label: '最后正文',
              children: detail.content == null
                ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无正文" />
                : <pre>{detail.content}</pre>,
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
      </header>
      {session === 'checking' && <Spin className="loading" />}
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
                      <Select allowClear placeholder="全部系统" className="filter-select" options={
                        systems.map(({ system_id, name }) => ({ value: system_id, label: `${name} (${system_id})` }))
                      } />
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
                  <Table rowKey="id" columns={runColumns} dataSource={runs.items} loading={loading} scroll={{ x: 985 }}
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
                key: 'systems', label: <><ApiOutlined /> 系统管理</>,
                children: <>
                  <div className="table-actions">
                    <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>添加系统</Button>
                  </div>
                  <Table rowKey="system_id" dataSource={systems} pagination={false} columns={[
                    { title: '系统名称', dataIndex: 'name' },
                    { title: '系统 ID', dataIndex: 'system_id', render: (id) => <code>{id}</code> },
                  ]} locale={{ emptyText: '暂无接入系统' }} />
                </>,
              },
              {
                key: 'example', label: <><ExperimentOutlined /> 测试案例</>,
                children: <Example onSettled={refresh} />,
              },
            ]} />
          </Card>
          <CredentialDialog mode="create" open={createOpen} onClose={() => setCreateOpen(false)}
            onExpired={endSession} onSubmit={() => { setCreateOpen(false); refresh(); message.success('系统已添加') }} />
          <RunDetails recordId={recordId} systems={names} onClose={() => setRecordId(null)} onError={onError} />
        </main>
      )}
      <CredentialDialog mode="login" open={session === 'login'} onSubmit={() => setSession('ready')} />
    </>
  )
}
