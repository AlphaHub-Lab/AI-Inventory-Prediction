import { spawnSync } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const browsersPath = resolve(frontendRoot, '.playwright-browsers')
const cliPath = resolve(frontendRoot, 'node_modules', '@playwright', 'test', 'cli.js')

process.env.PLAYWRIGHT_BROWSERS_PATH ??= browsersPath
const result = spawnSync(process.execPath, [cliPath, ...process.argv.slice(2)], {
  cwd: frontendRoot,
  env: process.env,
  stdio: 'inherit',
})

process.exit(result.status ?? 1)
