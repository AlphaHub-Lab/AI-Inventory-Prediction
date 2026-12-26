import React, { useEffect, useId, useRef } from 'react'
import { X } from 'lucide-react'

export interface ModalProps {
  open: boolean
  onClose: () => void
  title?: string
  titleId?: string
  className?: string
  backdropClassName?: string
  children: React.ReactNode
  closeOnBackdrop?: boolean
  error?: string
}

const openDialogs: symbol[] = []
let previousBodyOverflow = ''

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'area[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])'
].join(', ')

export default function Modal({
  open,
  onClose,
  title,
  titleId,
  className,
  backdropClassName,
  children,
  closeOnBackdrop = true,
  error
}: ModalProps): JSX.Element | null {
  const generatedId = useId()
  const resolvedTitleId = titleId ?? (title ? generatedId : undefined)
  const dialogRef = useRef<HTMLDivElement>(null)
  const dialogId = useRef(Symbol("dialog"))
  const onCloseRef = useRef(onClose)

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!open) return

    const id = dialogId.current
    if (openDialogs.length === 0) {
      previousBodyOverflow = document.body.style.overflow
      document.body.style.overflow = 'hidden'
    }
    openDialogs.push(id)
    const previouslyFocused =
      document.activeElement instanceof HTMLElement ? document.activeElement : null

    const dialog = dialogRef.current
    if (dialog && !dialog.contains(document.activeElement)) {
      const focusable = dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      if (focusable.length > 0) {
        focusable[0].focus()
      } else {
        dialog.focus()
      }
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (openDialogs[openDialogs.length - 1] !== id) return
      if (event.key === 'Escape') {
        event.stopPropagation()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') return

      const currentDialog = dialogRef.current
      if (!currentDialog) return
      const focusable = Array.from(
        currentDialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
      ).filter((el) => el.offsetParent !== null || el === document.activeElement)
      if (focusable.length === 0) {
        event.preventDefault()
        currentDialog.focus()
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      const active = document.activeElement

      if (event.shiftKey) {
        if (active === first || !currentDialog.contains(active)) {
          event.preventDefault()
          last.focus()
        }
      } else if (active === last || !currentDialog.contains(active)) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
      const wasTop = openDialogs[openDialogs.length - 1] === id
      const index = openDialogs.indexOf(id)
      if (index >= 0) openDialogs.splice(index, 1)
      if (openDialogs.length === 0) document.body.style.overflow = previousBodyOverflow
      if (wasTop && previouslyFocused && document.contains(previouslyFocused)) {
        previouslyFocused.focus()
      }
    }
  }, [open])

  if (!open) return null

  return (
    <div
      className={backdropClassName ?? 'modal-backdrop'}
      role="presentation"
      onMouseDown={(event) => {
        if (closeOnBackdrop && event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <div
        ref={dialogRef}
        className={className ? `modal-card ${className}` : 'modal-card'}
        role="dialog"
        aria-modal="true"
        aria-labelledby={resolvedTitleId}
        tabIndex={-1}
      >
        {title && (
          <div className="modal-header">
            <h2 id={resolvedTitleId}>{title}</h2>
            <button
              type="button"
              className="icon-button"
              aria-label={`Close ${title}`}
              onClick={onClose}
            >
              <X size={17} />
            </button>
          </div>
        )}
        {error && <div className="error-state" role="alert">{error}</div>}
        {children}
      </div>
    </div>
  )
}
