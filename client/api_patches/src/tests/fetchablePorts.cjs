// WinZapp patch: fetch() refuses some ports ("bad port"). A Windows whose
// dynamic range starts at 1024 can give one of them to a test server that asks
// for any port, and its tests then fail at random. Such a server asks again.
// Loaded by jest.config.js before every test file; listen({ port: 0 }) is not
// covered, no test uses it.
const net = require('net');

// https://fetch.spec.whatwg.org/#port-blocking, from 1024 on
const REFUSED = new Set([1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061,
  6000, 6566, 6665, 6666, 6667, 6668, 6669, 6679, 6697, 10080]);
const DONE = Symbol.for('winzapp.fetchablePorts');
const proto = net.Server.prototype;

if (!proto[DONE]) {
  proto[DONE] = true;
  const { listen, close } = proto;
  proto.listen = function (...args) {
    if (String(args[0]) !== '0') return listen.apply(this, args);
    const { emit } = this;
    this.emit = function (event, ...rest) {
      if (event === 'listening' && REFUSED.has(this.address()?.port)) {
        // the callback of this listen() still waits for 'listening': it is
        // asked again without one, once the refused port is let go
        this.emit = (name, ...more) => {
          if (name !== 'close') return emit.call(this, name, ...more);
          this.emit = emit;
          this.listen(0, typeof args[1] === 'string' ? args[1] : undefined);
          return true;
        };
        close.call(this);
        return true;
      }
      if (event === 'listening') this.emit = emit;
      return emit.call(this, event, ...rest);
    };
    return listen.apply(this, args);
  };
}
