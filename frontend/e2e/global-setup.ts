import { createServer } from 'vite'
import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, resolve, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export default async function globalSetup() {
  const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
  const workspaceRoot = resolve(root, '..')
  const runtimeDir = await mkdtemp(join(tmpdir(), 'stockwise-e2e-'))
  const databasePath = join(runtimeDir, 'inventory.sqlite').replaceAll('\\', '/')
  const frontendPort = Number(process.env.E2E_FRONTEND_PORT || '5173')
  const pythonPath = process.env.PYTHON || 'python'
  let backend: ChildProcess | undefined
  let server: Awaited<ReturnType<typeof createServer>> | undefined
  let backendOutput = ''

  try {
    backend = spawn(pythonPath, ['-u', 'scripts/e2e_server.py'], {
      cwd: resolve(workspaceRoot, 'backend'),
      env: {
        ...process.env,
        DATABASE_URL: `sqlite:///${databasePath}`,
        DATABASE_TOPOLOGY: 'shared',
        SECRET_KEY: 'stockwise-e2e-secret-key-not-for-real-use-2026',
        ENVIRONMENT: 'test',
        CORS_ORIGINS: `http://127.0.0.1:${frontendPort}`,
        SINGLE_DATABASE_MODE: '1',
        SKIP_ALEMBIC_STARTUP: '1',
        SKIP_SEEDING_STARTUP: '1',
        CHATBOT_MODEL_LOCAL_ONLY: 'false',
        LLM_API_KEY: '',
        E2E_BACKEND_PORT: '8765',
        E2E_FRONTEND_PORT: String(frontendPort),
      },
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    backend.stdout?.on('data', chunk => { backendOutput += chunk.toString() })
    backend.stderr?.on('data', chunk => { backendOutput += chunk.toString() })

    const backendExit = new Promise<number | null>(resolveExit => {
      backend?.once('exit', code => resolveExit(code))
    })
    const backendReady = async () => {
      const deadline = Date.now() + 45_000
      while (Date.now() < deadline) {
        if (backend?.exitCode !== null && backend?.exitCode !== undefined) {
          throw new Error(`Isolated API exited with code ${backend.exitCode}.\n${backendOutput}`)
        }
        try {
          const response = await fetch('http://127.0.0.1:8765/health')
          if (response.ok) return
        } catch { /* server is still starting */ }
        await new Promise(resolveDelay => setTimeout(resolveDelay, 300))
      }
      throw new Error(`Timed out starting isolated API.\n${backendOutput}`)
    }
    await backendReady()

    const previousBackendUrl = process.env.BACKEND_URL
    const previousApiUrl = process.env.VITE_API_URL
    process.env.BACKEND_URL = 'http://127.0.0.1:8765'
    process.env.VITE_API_URL = 'http://127.0.0.1:8765'
    try {
      server = await createServer({
        configFile: resolve(root, 'vite.config.ts'),
        mode: 'e2e',
        server: { host: '127.0.0.1', port: frontendPort, strictPort: true },
      })
    } finally {
      if (previousBackendUrl === undefined) delete process.env.BACKEND_URL
      else process.env.BACKEND_URL = previousBackendUrl
      if (previousApiUrl === undefined) delete process.env.VITE_API_URL
      else process.env.VITE_API_URL = previousApiUrl
    }
    await server.listen()

    return async () => {
      await server?.close()
      backend?.kill()
      await Promise.race([backendExit, new Promise(resolveDelay => setTimeout(resolveDelay, 5000))])
      const resolvedRuntime = resolve(runtimeDir)
      if (dirname(resolvedRuntime) === resolve(tmpdir()) && basename(resolvedRuntime).startsWith('stockwise-e2e-')) {
        await rm(resolvedRuntime, { recursive: true, force: true })
      }
    }
  } catch (error) {
    await server?.close()
    backend?.kill()
    await rm(runtimeDir, { recursive: true, force: true })
    throw error
  }
}
