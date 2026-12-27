// tests/fetchablePorts.cjs, loaded by jest.config.js for every test file.
import { createServer } from 'http';
import { Server } from 'net';

it.each([[0], ['0']])('a server that asks for port %p never keeps one fetch() refuses, and starts once', async (any) => {
  const server = createServer((_req, res) => res.end('ok'));
  const given: number[] = [];
  const address = jest.spyOn(Server.prototype, 'address');
  address.mockImplementationOnce(() => { given.push(6667); return { port: 6667 } as any; });
  const started = jest.fn();
  try {
    await new Promise<void>((resolve) => server.listen(any as number, '127.0.0.1', () => { started(); resolve(); }));
    expect(given).toEqual([6667]);
    const { port } = server.address() as any;
    expect(port).not.toBe(6667);
    expect(await (await fetch(`http://127.0.0.1:${port}`)).text()).toBe('ok');
    expect(started).toHaveBeenCalledTimes(1);
  } finally {
    address.mockRestore();
    await new Promise((resolve) => server.close(resolve));
  }
});

it('a server that names its port keeps it', async () => {
  const first = createServer();
  await new Promise<void>((resolve) => first.listen(0, '127.0.0.1', resolve));
  const { port } = first.address() as any;
  await new Promise((resolve) => first.close(resolve));
  const second = createServer();
  await new Promise<void>((resolve) => second.listen(port, '127.0.0.1', resolve));
  expect((second.address() as any).port).toBe(port);
  await new Promise((resolve) => second.close(resolve));
});
