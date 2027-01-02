import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Layout from './Layout'
import type { User } from '../types'

const ownerUser: User = {
  id: 'u-owner',
  email: 'owner@stockwise.test',
  full_name: 'Amogh Sonawane',
  role: 'business_owner',
  is_active: true,
  business_name: 'Demo Mart',
  business_type: 'grocery',
}

function mockMatchMedia(isMobile: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('900px') ? isMobile : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })
}

beforeEach(() => {
  localStorage.clear()
  vi.useFakeTimers()
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('Layout logo-docked sidebar', () => {
  it('follows hidden -> rail (hover near logo) -> expanded (hover box) -> hidden on desktop', () => {
    mockMatchMedia(false)
    const setPage = vi.fn()
    const { container } = render(
      <Layout page="dashboard" setPage={setPage} user={ownerUser} onLogout={vi.fn()}>
        <h1>Overview</h1>
      </Layout>
    )

    const sidebar = container.querySelector('#primary-sidebar')!
    const dockZone = container.querySelector('.logo-dock-zone')!
    const nav = container.querySelector('nav')!

    expect(sidebar.className).toContain('stage-hidden')

    fireEvent.mouseEnter(dockZone)
    expect(sidebar.className).toContain('stage-rail')

    // Resting on the sidebar header keeps it at thin symbol rail until hovering the rail body
    fireEvent.mouseEnter(sidebar)
    expect(sidebar.className).toContain('stage-rail')

    fireEvent.mouseEnter(nav)
    expect(sidebar.className).toContain('stage-expanded')

    fireEvent.mouseLeave(sidebar)
    act(() => {
      vi.advanceTimersByTime(260)
    })
    expect(sidebar.className).toContain('stage-hidden')
  })

  it('uses distinct icons for Reorder Replenishment and POS Checkout and all nav links', () => {
    mockMatchMedia(false)
    const { container } = render(
      <Layout page="dashboard" setPage={vi.fn()} user={ownerUser} onLogout={vi.fn()}>
        <div>Content</div>
      </Layout>
    )

    const buttons = Array.from(container.querySelectorAll('nav .nav-link'))
    const iconSignatures = buttons.map(btn => btn.querySelector('svg')?.innerHTML || '')
    expect(buttons.length).toBeGreaterThanOrEqual(10)
    expect(new Set(iconSignatures).size).toBe(iconSignatures.length)
  })

  it('opens and closes the mobile sidebar ONLY by tapping the Stockwise logo', () => {
    mockMatchMedia(true)
    const setPage = vi.fn()
    const { container } = render(
      <Layout page="dashboard" setPage={setPage} user={ownerUser} onLogout={vi.fn()}>
        <h1>Overview</h1>
      </Layout>
    )

    const sidebar = container.querySelector('#primary-sidebar')!
    const mobileLogo = screen.getByRole('button', { name: /Tap Stockwise logo to open navigation menu/i })
    expect(sidebar.className).not.toContain('mobile-open')
    expect(mobileLogo.getAttribute('aria-expanded')).toBe('false')

    fireEvent.click(mobileLogo)
    expect(sidebar.className).toContain('mobile-open')
    expect(mobileLogo.getAttribute('aria-expanded')).toBe('true')

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(sidebar.className).not.toContain('mobile-open')
    expect(document.activeElement).toBe(mobileLogo)

    fireEvent.click(mobileLogo)
    fireEvent.click(screen.getByRole('button', { name: 'POS Checkout' }))
    expect(setPage).toHaveBeenCalledWith('checkout')
    expect(sidebar.className).not.toContain('mobile-open')
  })
})
