import { create } from 'zustand'
import { toast } from 'sonner'

export interface Notification {
  id: string
  type: 'success' | 'error' | 'info' | 'warning'
  title: string
  description?: string
  duration?: number
}

interface NotificationState {
  notifications: Notification[]
  addNotification: (notification: Omit<Notification, 'id'>) => void
  removeNotification: (id: string) => void
  clearAll: () => void
}

/**
 * Hooks report results through this store. Each notification is also shown as
 * a toast; previously nothing rendered the store, so errors such as a failed
 * login were never visible to the user.
 */
function showToast({ type, title, description, duration }: Omit<Notification, 'id'>): void {
  const options = { description, duration }
  switch (type) {
    case 'success':
      toast.success(title, options)
      break
    case 'error':
      toast.error(title, options)
      break
    case 'warning':
      toast.warning(title, options)
      break
    default:
      toast.info(title, options)
  }
}

export const useNotificationStore = create<NotificationState>((set) => ({
  notifications: [],

  addNotification: (notification) => {
    showToast(notification)
    set((state) => ({
      // Keep only the latest entries; the list is informational.
      notifications: [...state.notifications, { ...notification, id: crypto.randomUUID() }].slice(-50),
    }))
  },

  removeNotification: (id) =>
    set((state) => ({
      notifications: state.notifications.filter((n) => n.id !== id),
    })),

  clearAll: () => set({ notifications: [] }),
}))
