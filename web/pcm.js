class ClinicPcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.phase = 0;
    this.sum = 0;
    this.count = 0;
    this.samples = new Int16Array(1600);
    this.offset = 0;
  }

  process(inputs, outputs) {
    const input = inputs[0]?.[0];
    const output = outputs[0]?.[0];
    output?.fill(0);
    if (!input) return true;
    for (const sample of input) {
      this.phase += 16000;
      this.sum += sample;
      this.count += 1;
      if (this.phase >= sampleRate) {
        this.phase -= sampleRate;
        const value = Math.max(-1, Math.min(1, this.sum / this.count));
        this.samples[this.offset++] = value * (value < 0 ? 32768 : 32767);
        this.sum = 0;
        this.count = 0;
        if (this.offset === this.samples.length) {
          this.port.postMessage(this.samples.buffer, [this.samples.buffer]);
          this.samples = new Int16Array(1600);
          this.offset = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor("clinic-pcm", ClinicPcm);
