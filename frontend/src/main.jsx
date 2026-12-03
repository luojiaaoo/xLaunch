import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App as AntApp, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import 'antd/dist/reset.css'
import './styles.css'
import { Console } from './Console'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: { colorPrimary: '#2855d9', borderRadius: 8, colorText: '#172239' },
        components: { Table: { headerBg: '#f7f9fc', headerColor: '#42526d' } },
      }}
    >
      <AntApp><Console /></AntApp>
    </ConfigProvider>
  </StrictMode>,
)
