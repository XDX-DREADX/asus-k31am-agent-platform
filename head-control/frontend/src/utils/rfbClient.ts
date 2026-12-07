/**
 * Ringan & murni TypeScript RFC 6143 RFB (VNC over WebSocket / noVNC) client.
 * Mendukung Security Type None (1) dan VNC Authentication (2), Raw & CopyRect & DesktopSize,
 * input mouse/touch serta keyboard X11 keysyms.
 */

export interface RfbCallbacks {
  onStatus: (state: 'connecting' | 'connected' | 'disconnected' | 'error', detail?: string) => void;
  onResolution: (width: number, height: number) => void;
  onLatency: (ms: number) => void;
}

const KEYSYM_MAP: Record<string, number> = {
  Backspace: 0xff08,
  Tab: 0xff09,
  Enter: 0xff0d,
  Escape: 0xff1b,
  Insert: 0xff63,
  Delete: 0xffff,
  Home: 0xff50,
  End: 0xff57,
  PageUp: 0xff55,
  PageDown: 0xff56,
  ArrowLeft: 0xff51,
  ArrowUp: 0xff52,
  ArrowRight: 0xff53,
  ArrowDown: 0xff54,
  Shift: 0xffe1,
  Control: 0xffe3,
  Alt: 0xffe9,
  Meta: 0xffeb,
  F1: 0xffbe,
  F2: 0xffbf,
  F3: 0xffc0,
  F4: 0xffc1,
  F5: 0xffc2,
  F6: 0xffc3,
  F7: 0xffc4,
  F8: 0xffc5,
  F9: 0xffc6,
  F10: 0xffc7,
  F11: 0xffc8,
  F12: 0xffc9,
};

export function domKeyToX11Keysym(key: string): number {
  if (KEYSYM_MAP[key]) return KEYSYM_MAP[key];
  if (key.length === 1) return key.charCodeAt(0);
  return 0;
}

class ByteBufferReader {
  private buf = new Uint8Array(0);

  append(chunk: Uint8Array): void {
    const next = new Uint8Array(this.buf.length + chunk.length);
    next.set(this.buf, 0);
    next.set(chunk, this.buf.length);
    this.buf = next;
  }

  get length(): number {
    return this.buf.length;
  }

  peekUint8(offset: number): number {
    return this.buf[offset];
  }

  peekUint16(offset: number): number {
    return (this.buf[offset] << 8) | this.buf[offset + 1];
  }

  peekUint32(offset: number): number {
    return (
      ((this.buf[offset] << 24) |
        (this.buf[offset + 1] << 16) |
        (this.buf[offset + 2] << 8) |
        this.buf[offset + 3]) >>>
      0
    );
  }

  peekInt32(offset: number): number {
    return (
      (this.buf[offset] << 24) |
      (this.buf[offset + 1] << 16) |
      (this.buf[offset + 2] << 8) |
      this.buf[offset + 3]
    );
  }

  consume(count: number): Uint8Array {
    const slice = this.buf.slice(0, count);
    this.buf = this.buf.slice(count);
    return slice;
  }
}

// Implementasi DES block tunggal (untuk VNC Auth challenge 16-byte)
const DES_PC1 = [57,49,41,33,25,17,9,1,58,50,42,34,26,18,10,2,59,51,43,35,27,19,11,3,60,52,44,36,63,55,47,39,31,23,15,7,62,54,46,38,30,22,14,6,61,53,45,37,29,21,13,5,28,20,12,4];
const DES_PC2 = [14,17,11,24,1,5,3,28,15,6,21,10,23,19,12,4,26,8,16,7,27,20,13,2,41,52,31,37,47,55,30,40,51,45,33,48,44,49,39,56,34,53,46,42,50,36,29,32];
const DES_SHIFTS = [1,1,2,2,2,2,2,2,1,2,2,2,2,2,2,1];
const DES_IP = [58,50,42,34,26,18,10,2,60,52,44,36,28,20,12,4,62,54,46,38,30,22,14,6,64,56,48,40,32,24,16,8,57,49,41,33,25,17,9,1,59,51,43,35,27,19,11,3,61,53,45,37,29,21,13,5,63,55,47,39,31,23,15,7];
const DES_FP = [40,8,48,16,56,24,64,32,39,7,47,15,55,23,63,31,38,6,46,14,54,22,62,30,37,5,45,13,53,21,61,29,36,4,44,12,52,20,60,28,35,3,43,11,51,19,59,27,34,2,42,10,50,18,58,26,33,1,41,9,49,17,57,25];
const DES_E = [32,1,2,3,4,5,4,5,6,7,8,9,8,9,10,11,12,13,12,13,14,15,16,17,16,17,18,19,20,21,20,21,22,23,24,25,24,25,26,27,28,29,28,29,30,31,32,1];
const DES_P = [16,7,20,21,29,12,28,17,1,15,23,26,5,18,31,10,2,8,24,14,32,27,3,9,19,13,30,6,22,11,4,25];
const DES_S = [
  [14,4,13,1,2,15,11,8,3,10,6,12,5,9,0,7,0,15,7,4,14,2,13,1,10,6,12,11,9,5,3,8,4,1,14,8,13,6,2,11,15,12,9,7,3,10,5,0,15,12,8,2,4,9,1,7,5,11,3,14,10,0,6,13],
  [15,1,8,14,6,11,3,4,9,7,2,13,12,0,5,10,3,13,4,7,15,2,8,14,12,0,1,10,6,9,11,5,0,14,7,11,10,4,13,1,5,8,12,6,9,3,2,15,13,8,10,1,3,15,4,2,11,6,7,12,0,5,14,9],
  [10,0,9,14,6,3,15,5,1,13,12,7,11,4,2,8,13,7,0,9,3,4,6,10,2,8,5,14,12,11,15,1,13,6,4,9,8,15,3,0,11,1,2,12,5,10,14,7,1,10,13,0,6,9,8,7,4,15,14,3,11,5,2,12],
  [7,13,14,3,0,6,9,10,1,2,8,5,11,12,4,15,13,8,11,5,6,15,0,3,4,7,2,12,1,10,14,9,10,6,9,0,12,11,7,13,15,1,3,14,5,2,8,4,3,15,0,6,10,1,13,8,9,4,5,11,12,7,2,14],
  [2,12,4,1,7,10,11,6,8,5,3,15,13,0,14,9,14,11,2,12,4,7,13,1,5,0,15,10,3,9,8,6,4,2,1,11,10,13,7,8,15,9,12,5,6,3,0,14,11,8,12,7,1,14,2,13,6,15,0,9,10,4,5,3],
  [12,1,10,15,9,2,6,8,0,13,3,4,14,7,5,11,10,15,4,2,7,12,9,5,6,1,13,14,0,11,3,8,9,14,15,5,2,8,12,3,7,0,4,10,1,13,11,6,4,3,2,12,9,5,15,10,11,14,1,7,6,0,8,13],
  [4,11,2,14,15,0,8,13,3,12,9,7,5,10,6,1,13,0,11,7,4,9,1,10,14,3,5,12,2,15,8,6,1,4,11,13,12,3,7,14,10,15,6,8,0,5,9,2,6,11,13,8,1,4,10,7,9,5,0,15,14,2,3,12],
  [13,2,8,4,6,15,11,1,10,9,3,14,5,0,12,7,1,15,13,8,10,3,7,4,12,5,6,11,0,14,9,2,7,11,4,1,9,12,14,2,0,6,10,13,15,3,5,8,2,1,14,7,4,10,8,13,15,12,9,0,3,5,6,11],
];

function bytesToBits(b: Uint8Array): number[] {
  const out: number[] = [];
  for (let i = 0; i < b.length; i++) {
    for (let s = 7; s >= 0; s--) out.push((b[i] >> s) & 1);
  }
  return out;
}

function bitsToBytes(bits: number[]): Uint8Array {
  const out = new Uint8Array(bits.length / 8);
  for (let i = 0; i < out.length; i++) {
    let v = 0;
    for (let j = 0; j < 8; j++) v = (v << 1) | bits[i * 8 + j];
    out[i] = v;
  }
  return out;
}

function permute(src: number[], tbl: number[]): number[] {
  return tbl.map((idx) => src[idx - 1]);
}

function encryptVncChallenge(password: string, challenge16: Uint8Array): Uint8Array {
  const keyBytes = new Uint8Array(8);
  for (let i = 0; i < Math.min(8, password.length); i++) {
    const ch = password.charCodeAt(i) & 0xff;
    // RFB membalik urutan bit pada setiap byte key DES
    let rev = 0;
    for (let b = 0; b < 8; b++) rev = (rev << 1) | ((ch >> b) & 1);
    keyBytes[i] = rev;
  }

  const pc1 = permute(bytesToBits(keyBytes), DES_PC1);
  let C = pc1.slice(0, 28);
  let D = pc1.slice(28, 56);
  const subkeys: number[][] = [];
  for (let r = 0; r < 16; r++) {
    const sh = DES_SHIFTS[r];
    C = C.slice(sh).concat(C.slice(0, sh));
    D = D.slice(sh).concat(D.slice(0, sh));
    subkeys.push(permute(C.concat(D), DES_PC2));
  }

  const out = new Uint8Array(16);
  for (let blk = 0; blk < 2; blk++) {
    const ip = permute(bytesToBits(challenge16.slice(blk * 8, blk * 8 + 8)), DES_IP);
    let L = ip.slice(0, 32);
    let R = ip.slice(32, 64);
    for (let r = 0; r < 16; r++) {
      const exp = permute(R, DES_E);
      const xored = exp.map((bit, idx) => bit ^ subkeys[r][idx]);
      const sOut: number[] = [];
      for (let s = 0; s < 8; s++) {
        const g = xored.slice(s * 6, s * 6 + 6);
        const row = (g[0] << 1) | g[5];
        const col = (g[1] << 3) | (g[2] << 2) | (g[3] << 1) | g[4];
        const val = DES_S[s][row * 16 + col];
        for (let b = 3; b >= 0; b--) sOut.push((val >> b) & 1);
      }
      const pOut = permute(sOut, DES_P);
      const nextR = L.map((bit, idx) => bit ^ pOut[idx]);
      L = R;
      R = nextR;
    }
    out.set(bitsToBytes(permute(R.concat(L), DES_FP)), blk * 8);
  }
  return out;
}

type RfbPhase =
  | 'WAIT_VERSION'
  | 'WAIT_SECURITY_TYPES'
  | 'WAIT_SECURITY_V33'
  | 'WAIT_VNC_CHALLENGE'
  | 'WAIT_SECURITY_RESULT'
  | 'WAIT_SERVER_INIT'
  | 'ACTIVE';

export class WebSocketRfbClient {
  private ws: WebSocket | null = null;
  private reader = new ByteBufferReader();
  private phase: RfbPhase = 'WAIT_VERSION';
  private protoMinor = 8;
  private fbWidth = 1024;
  private fbHeight = 768;
  private pendingRects = 0;
  private lastReqTs = 0;
  private closed = false;

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly password: string,
    private readonly callbacks: RfbCallbacks
  ) {}

  connect(wsUrl: string): void {
    this.closed = false;
    this.phase = 'WAIT_VERSION';
    this.callbacks.onStatus('connecting');
    const ws = new WebSocket(wsUrl, ['binary']);
    ws.binaryType = 'arraybuffer';
    this.ws = ws;

    ws.onopen = () => {
      this.lastReqTs = performance.now();
    };
    ws.onmessage = (ev) => {
      if (ev.data instanceof ArrayBuffer) {
        this.reader.append(new Uint8Array(ev.data));
        this.processBuffer();
      }
    };
    ws.onerror = () => {
      if (!this.closed) this.callbacks.onStatus('error', 'Koneksi WebSocket RFB gagal.');
    };
    ws.onclose = (ev) => {
      if (!this.closed) {
        this.callbacks.onStatus(
          ev.code === 4401 ? 'error' : 'disconnected',
          ev.code === 4401 ? 'Token sesi Remote Desktop kedaluwarsa (4401).' : undefined
        );
      }
    };
  }

  disconnect(): void {
    this.closed = true;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      this.ws.close();
    }
    this.ws = null;
    this.callbacks.onStatus('disconnected');
  }

  sendPointer(x: number, y: number, buttonMask: number): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN || this.phase !== 'ACTIVE') return;
    const msg = new Uint8Array(6);
    msg[0] = 5;
    msg[1] = buttonMask & 0xff;
    msg[2] = (x >> 8) & 0xff;
    msg[3] = x & 0xff;
    msg[4] = (y >> 8) & 0xff;
    msg[5] = y & 0xff;
    this.ws.send(msg);
  }

  sendKey(keysym: number, down: boolean): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN || this.phase !== 'ACTIVE' || !keysym) return;
    const msg = new Uint8Array(8);
    msg[0] = 4;
    msg[1] = down ? 1 : 0;
    msg[4] = (keysym >>> 24) & 0xff;
    msg[5] = (keysym >>> 16) & 0xff;
    msg[6] = (keysym >>> 8) & 0xff;
    msg[7] = keysym & 0xff;
    this.ws.send(msg);
  }

  sendCtrlAltDel(): void {
    this.sendKey(0xffe3, true);
    this.sendKey(0xffe9, true);
    this.sendKey(0xffff, true);
    this.sendKey(0xffff, false);
    this.sendKey(0xffe9, false);
    this.sendKey(0xffe3, false);
  }

  private requestFramebufferUpdate(incremental: boolean): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    this.lastReqTs = performance.now();
    const msg = new Uint8Array(10);
    msg[0] = 3;
    msg[1] = incremental ? 1 : 0;
    msg[6] = (this.fbWidth >> 8) & 0xff;
    msg[7] = this.fbWidth & 0xff;
    msg[8] = (this.fbHeight >> 8) & 0xff;
    msg[9] = this.fbHeight & 0xff;
    this.ws.send(msg);
  }

  private sendPixelFormatAndEncodings(): void {
    if (!this.ws) return;
    // SetPixelFormat: 32bpp, depth 24, little-endian, RGBX (R=0,G=8,B=16)
    const pf = new Uint8Array(20);
    pf[0] = 0;
    pf[4] = 32; // bpp
    pf[5] = 24; // depth
    pf[6] = 0; // big-endian = false
    pf[7] = 1; // true-colour = true
    pf[9] = 255;
    pf[11] = 255;
    pf[13] = 255;
    pf[14] = 0; // red shift
    pf[15] = 8; // green shift
    pf[16] = 16; // blue shift
    this.ws.send(pf);

    // SetEncodings: Raw (0), CopyRect (1), DesktopSize (-223)
    const enc = new Uint8Array(16);
    const dv = new DataView(enc.buffer);
    enc[0] = 2;
    dv.setUint16(2, 3, false);
    dv.setInt32(4, 0, false);
    dv.setInt32(8, 1, false);
    dv.setInt32(12, -223, false);
    this.ws.send(enc);
  }

  private processBuffer(): void {
    while (this.reader.length > 0) {
      if (this.phase === 'WAIT_VERSION') {
        if (this.reader.length < 12) return;
        const verStr = new TextDecoder().decode(this.reader.consume(12));
        this.protoMinor = verStr.includes('003.003') ? 3 : verStr.includes('003.007') ? 7 : 8;
        const reply = `RFB 003.00${this.protoMinor}\n`;
        this.ws?.send(new TextEncoder().encode(reply));
        this.phase = this.protoMinor === 3 ? 'WAIT_SECURITY_V33' : 'WAIT_SECURITY_TYPES';
        continue;
      }

      if (this.phase === 'WAIT_SECURITY_V33') {
        if (this.reader.length < 4) return;
        const secType = this.reader.peekUint32(0);
        this.reader.consume(4);
        if (secType === 1) {
          this.ws?.send(new Uint8Array([1])); // ClientInit shared=1
          this.phase = 'WAIT_SERVER_INIT';
        } else if (secType === 2) {
          this.phase = 'WAIT_VNC_CHALLENGE';
        } else {
          this.callbacks.onStatus('error', `Security type RFB ${secType} tidak didukung.`);
          this.disconnect();
          return;
        }
        continue;
      }

      if (this.phase === 'WAIT_SECURITY_TYPES') {
        const count = this.reader.peekUint8(0);
        if (count === 0) {
          if (this.reader.length < 5) return;
          this.callbacks.onStatus('error', 'Server menolak koneksi RFB.');
          this.disconnect();
          return;
        }
        if (this.reader.length < 1 + count) return;
        const types = Array.from(this.reader.consume(1 + count).slice(1));
        if (types.includes(1)) {
          this.ws?.send(new Uint8Array([1]));
          this.phase = this.protoMinor >= 8 ? 'WAIT_SECURITY_RESULT' : 'WAIT_SERVER_INIT';
          if (this.protoMinor < 8) this.ws?.send(new Uint8Array([1]));
        } else if (types.includes(2)) {
          this.ws?.send(new Uint8Array([2]));
          this.phase = 'WAIT_VNC_CHALLENGE';
        } else {
          this.callbacks.onStatus('error', 'Server mewajibkan tipe autentikasi non-VNC.');
          this.disconnect();
          return;
        }
        continue;
      }

      if (this.phase === 'WAIT_VNC_CHALLENGE') {
        if (this.reader.length < 16) return;
        const challenge = this.reader.consume(16);
        this.ws?.send(encryptVncChallenge(this.password, challenge));
        this.phase = 'WAIT_SECURITY_RESULT';
        continue;
      }

      if (this.phase === 'WAIT_SECURITY_RESULT') {
        if (this.reader.length < 4) return;
        const res = this.reader.peekUint32(0);
        this.reader.consume(4);
        if (res !== 0) {
          this.callbacks.onStatus('error', 'Autentikasi VNC gagal (password salah).');
          this.disconnect();
          return;
        }
        this.ws?.send(new Uint8Array([1])); // ClientInit shared=1
        this.phase = 'WAIT_SERVER_INIT';
        continue;
      }

      if (this.phase === 'WAIT_SERVER_INIT') {
        if (this.reader.length < 24) return;
        const w = this.reader.peekUint16(0);
        const h = this.reader.peekUint16(2);
        const nameLen = this.reader.peekUint32(20);
        if (this.reader.length < 24 + nameLen) return;
        this.reader.consume(24 + nameLen);
        this.fbWidth = w;
        this.fbHeight = h;
        this.canvas.width = w;
        this.canvas.height = h;
        this.callbacks.onResolution(w, h);
        this.callbacks.onStatus('connected');
        this.phase = 'ACTIVE';
        this.sendPixelFormatAndEncodings();
        this.requestFramebufferUpdate(false);
        continue;
      }

      // Phase ACTIVE: proses pesan Server -> Client
      if (this.pendingRects > 0) {
        if (this.reader.length < 12) return;
        const rx = this.reader.peekUint16(0);
        const ry = this.reader.peekUint16(2);
        const rw = this.reader.peekUint16(4);
        const rh = this.reader.peekUint16(6);
        const enc = this.reader.peekInt32(8);

        if (enc === -223) {
          this.reader.consume(12);
          this.fbWidth = rw;
          this.fbHeight = rh;
          this.canvas.width = rw;
          this.canvas.height = rh;
          this.callbacks.onResolution(rw, rh);
          this.pendingRects--;
        } else if (enc === 1) {
          if (this.reader.length < 16) return;
          this.reader.consume(12);
          const sx = this.reader.peekUint16(0);
          const sy = this.reader.peekUint16(2);
          this.reader.consume(4);
          const ctx = this.canvas.getContext('2d');
          if (ctx && rw > 0 && rh > 0) {
            const img = ctx.getImageData(sx, sy, rw, rh);
            ctx.putImageData(img, rx, ry);
          }
          this.pendingRects--;
        } else {
          // Raw encoding (0): rw * rh * 4 bytes
          const need = 12 + rw * rh * 4;
          if (this.reader.length < need) return;
          this.reader.consume(12);
          const px = this.reader.consume(rw * rh * 4);
          const ctx = this.canvas.getContext('2d');
          if (ctx && rw > 0 && rh > 0) {
            const imgData = ctx.createImageData(rw, rh);
            for (let i = 0; i < px.length; i += 4) {
              imgData.data[i] = px[i];
              imgData.data[i + 1] = px[i + 1];
              imgData.data[i + 2] = px[i + 2];
              imgData.data[i + 3] = 255;
            }
            ctx.putImageData(imgData, rx, ry);
          }
          this.pendingRects--;
        }

        if (this.pendingRects === 0) {
          if (this.lastReqTs > 0) {
            this.callbacks.onLatency(Math.max(1, Math.round(performance.now() - this.lastReqTs)));
          }
          this.requestFramebufferUpdate(true);
        }
        continue;
      }

      const msgType = this.reader.peekUint8(0);
      if (msgType === 0) {
        if (this.reader.length < 4) return;
        this.pendingRects = this.reader.peekUint16(2);
        this.reader.consume(4);
        if (this.pendingRects === 0) this.requestFramebufferUpdate(true);
      } else if (msgType === 2) {
        this.reader.consume(1); // Bell
      } else if (msgType === 3) {
        if (this.reader.length < 8) return;
        const len = this.reader.peekUint32(4);
        if (this.reader.length < 8 + len) return;
        this.reader.consume(8 + len);
      } else {
        this.reader.consume(1);
      }
    }
  }
}
