import { createApp } from 'vue'
import App from './App.vue'
import AdminApp from './AdminApp.vue'
import './styles.css'

const root = location.pathname.replace(/\/$/, '') === '/admin' ? AdminApp : App
createApp(root).mount('#app')
