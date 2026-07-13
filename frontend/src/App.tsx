import { BrowserRouter, Routes, Route, useLocation } from 'react-router-dom'
import { Hero } from './components/Hero'
import { MarqueeScroller } from './components/MarqueeScroller'

function BoardPage() {
  return (
    <iframe
      src="/board"
      title="会议日程看板"
      style={{ width: '100vw', height: '100vh', border: 'none' }}
    />
  )
}

function AppContent() {
  const location = useLocation()

  if (location.pathname === '/board') {
    return <BoardPage />
  }

  return (
    <div className="min-h-screen bg-[#f9fafb] flex flex-col items-center justify-center px-4 md:px-8 lg:px-16 py-12">
      <Hero />
      <MarqueeScroller />
    </div>
  )
}

function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<AppContent />} />
        <Route path="/board" element={<AppContent />} />
      </Routes>
    </BrowserRouter>
  )
}

export default App
