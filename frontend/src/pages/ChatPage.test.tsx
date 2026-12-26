import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ChatPage from './ChatPage'

describe('ChatPage', () => {
  it('renders chat page and initial assistant message with 1000-character limit', () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ llm_model: 'Test Model' }), { status: 200 })
    )
    render(<ChatPage />)
    expect(screen.getByText(/Inventory AI assistant/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/Ask Stockwise AI/i)).toHaveAttribute('maxlength', '1000')
    vi.restoreAllMocks()
  })
})
