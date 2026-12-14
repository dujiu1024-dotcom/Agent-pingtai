import React from 'react'
import ReactDOM from 'react-dom/client'

import '@/styles-restored.css'
import App from '@/App'
import AppProviders from '@/providers/AppProviders'
import '@/components/design-system.css'
import '@/theme.css'
import '@/styles.css'
import '@/styles-polish.css'
import '@/responsive-layout.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <AppProviders>
      <App />
    </AppProviders>
  </React.StrictMode>,
)
