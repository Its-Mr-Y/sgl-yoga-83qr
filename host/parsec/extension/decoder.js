// Parsec asks for "prefer-hardware". With no hardware video decoder that closes the
// decoder and the picture stays black, so ask for software decoding instead.
// Decoder errors and a 5 second summary go to the console, which the launcher logs.
if (window.VideoDecoder) {
  const Native = window.VideoDecoder;
  window.VideoDecoder = class extends Native {
    constructor(init) {
      const seen = { in: 0, out: 0, size: "" };
      super({
        output: (frame) => {
          seen.out++;
          seen.size = frame.displayWidth + "x" + frame.displayHeight;
          init.output(frame);
        },
        error: (e) => {
          console.log("sgl-decoder error: " + e.name + ": " + e.message);
          init.error(e);
        },
      });
      this.seen = seen;
      const timer = setInterval(() => {
        console.log(`sgl-decoder ${this.state} in=${seen.in} out=${seen.out} queued=${this.decodeQueueSize} ${seen.size}`);
        if (this.state === "closed") clearInterval(timer);
      }, 5000);
    }
    configure(config) {
      console.log("sgl-decoder configure " + config.codec);
      super.configure({ ...config, hardwareAcceleration: "prefer-software" });
    }
    decode(chunk) {
      this.seen.in++;
      super.decode(chunk);
    }
  };
}
