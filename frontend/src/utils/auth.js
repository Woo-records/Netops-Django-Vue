const TOKEN_KEY = 'netops_token'
const REFRESH_KEY = 'netops_refresh'

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function getRefreshToken() {
  return localStorage.getItem(REFRESH_KEY) || ''
}

export function setToken(token) {
  localStorage.setItem(TOKEN_KEY, token)
}

export function setRefreshToken(token) {
  if (token) localStorage.setItem(REFRESH_KEY, token)
}

export function setAuth({ access, refresh }) {
  if (access) setToken(access)
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh)
}

export function clearAuth() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(REFRESH_KEY)
}
