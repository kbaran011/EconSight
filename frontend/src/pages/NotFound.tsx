import { Link } from 'react-router-dom'

export default function NotFound() {
  return (
    <div className="max-w-2xl">
      <p className="section-label">Error 404</p>
      <h1 className="font-serif font-bold text-[28px] tracking-tight text-[var(--text-primary)]">Page not found</h1>
      <p className="text-sm text-[var(--text-secondary)] mt-1 mb-5">There is nothing at this address.</p>
      <Link
        to="/dashboard"
        className="inline-block bg-[var(--primary)] text-white text-[13px] font-semibold px-5 py-2.5 rounded-[6px] hover:bg-[var(--primary-dark)] transition-colors"
      >
        Go to the dashboard
      </Link>
    </div>
  )
}
