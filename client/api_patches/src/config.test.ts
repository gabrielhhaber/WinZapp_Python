// Replaces the upstream test of the same name: this configuration is fixed and
// takes one value from outside, the browser profile's folder (see config.ts).
import { mkdtempSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import path from 'path';

const originalEnv = process.env;
let directory: string;
let cwd: jest.SpyInstance;

beforeEach(() => {
  directory = mkdtempSync(path.join(tmpdir(), 'winzapp-config-'));
  cwd = jest.spyOn(process, 'cwd').mockReturnValue(directory);
  process.env = { ...originalEnv };
  delete process.env.WINZAPP_USER_DATA_DIR;
  jest.resetModules();
});

afterEach(() => {
  process.env = originalEnv;
  cwd.mockRestore();
  rmSync(directory, { recursive: true, force: true });
});

it('never takes the profile folder, or anything else, from a .env file', async () => {
  writeFileSync(
    path.join(directory, '.env'),
    'WINZAPP_USER_DATA_DIR=/elsewhere/\nSECRET_KEY=other\nPORT=24552\n'
  );
  const { default: config } = await import('./config');
  expect(config.customUserDataDir).toBe('./userDataDir/');
  expect(config.secretKey).toBe('THISISMYSECURETOKEN');
  expect(config.port).toBe('6300');
  expect(process.env.WINZAPP_USER_DATA_DIR).toBeUndefined();
});

it('takes only the profile folder from the environment', async () => {
  process.env.WINZAPP_USER_DATA_DIR = '/profiles/one/';
  process.env.SECRET_KEY = 'other';
  process.env.PORT = '24552';
  const { default: config } = await import('./config');
  expect(config.customUserDataDir).toBe('/profiles/one/');
  expect(config.secretKey).toBe('THISISMYSECURETOKEN');
  expect(config.port).toBe('6300');
});
