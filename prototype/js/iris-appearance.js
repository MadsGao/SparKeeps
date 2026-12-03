import { makeBot, autoRun, CLIP, STATES, hex2hs } from "./frakio/ghost-engine.js?v=06d4d94495";

const motion = matchMedia("(prefers-reduced-motion: reduce)");
class IrisGhost extends HTMLElement {
  static observedAttributes = ["pose", "look", "px"];
  connectedCallback() {
    this.events = new AbortController();
    const options = { signal: this.events.signal };
    this.theme = new MutationObserver(() => this.build());
    this.theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    this.visibility = new IntersectionObserver(([entry]) => {
      this.inView = entry.isIntersecting;
      if (this.inView && !this.bot) this.build();
      if (!this.inView) this.release();
    });
    this.visibility.observe(this);
    motion.addEventListener("change", () => this.build(), options);
    document.addEventListener("visibilitychange", () => this.build(), options);
    this.portrait = this.closest(".companion-portrait");
    if (this.portrait) {
      const log = this.closest(".drawer").querySelector(".chat-log");
      log?.addEventListener("scroll", () => {
        log.classList.toggle("scrolled", log.scrollTop > 1);
        if (this.pose === "idle" && !this.acknowledging) this.scheduleIdle(true);
      }, { ...options, passive: true });
    }
    this.launcher = this.closest("#iris-launch");
    if (this.launcher) this.watchPointer(this.launcher, options);
    this.inView = true;
    this.build();
  }
  disconnectedCallback() {
    this.events.abort();
    this.theme.disconnect();
    this.visibility.disconnect();
    this.release();
  }
  get pose() { return this.getAttribute("pose") || "idle"; }
  stopActions() {
    clearTimeout(this.idleTimer);
    clearTimeout(this.ackTimer);
    this.acknowledging = false;
    this.launcherActing = false;
    this.stop?.();
    this.stop = null;
    this.bot?.stopClip();
  }
  release() {
    this.stopActions();
    this.bot?.destroy();
    this.bot = null;
    this.replaceChildren();
  }
  attributeChangedCallback(key, before, after) {
    if (!this.isConnected || before === after || !this.theme) return;
    if (key !== "pose") this.build();
    else if (!(this.acknowledging && this.pose === "idle")) this.setPose();
  }
  build() {
    this.release();
    if (!this.inView || document.hidden) return;
    const look = JSON.parse(this.getAttribute("look"));
    const px = Number(this.getAttribute("px")) || { s: 44, m: 60, l: 80 }[look.size];
    const [h, s] = hex2hs(look.color);
    this.style.setProperty("--ghost-size", px + "px");
    this.bot = makeBot(this, { px: Math.round(px * 1.22), shape: look.shape, prop: look.prop, h, s,
      dark: document.documentElement.dataset.theme === "dark", staticPose: motion.matches || this.hasAttribute("thumbnail") });
    this.setPose();
  }
  setPose() {
    this.stopActions();
    if (!this.bot) return;
    const pose = this.pose;
    if (motion.matches || pose === "idle" || this.hasAttribute("lab")) this.bot.setState(pose);
    else this.stop = autoRun([this.bot], pose);
    if (pose === "idle") {
      if (this.launcher && !motion.matches) this.scheduleLauncherExpression();
      else this.scheduleIdle();
    }
  }
  scheduleIdle(interrupt = false) {
    clearTimeout(this.idleTimer);
    if (!this.portrait || !this.bot || motion.matches) return;
    if (interrupt) this.bot.stopClip();
    this.idleTimer = setTimeout(() => {
      const choices = ["breathe", "breathe", "look", "look", "hop"].filter(clip => clip !== this.lastIdle);
      this.lastIdle = choices[Math.floor(Math.random() * choices.length)];
      this.bot.play(this.lastIdle);
      this.scheduleIdle();
    }, 8000 + Math.random() * 7000);
  }
  acknowledge() {
    if (!this.bot || document.hidden) return;
    this.stopActions();
    this.acknowledging = true;
    if (motion.matches) this.bot.setState("happy");
    else this.bot.play("acknowledge");
    this.ackTimer = setTimeout(() => this.setPose(), 380);
  }
  playClip(id) {
    this.stopActions();
    if (!motion.matches) this.bot?.play(id);
  }
  scheduleLauncherExpression() {
    const perform = () => {
      const quiet = performance.now() - (this.lastPointerMove ?? -Infinity);
      if (quiet < 2400) {
        this.idleTimer = setTimeout(perform, 2400 - quiet);
        return;
      }
      const expressions = [["happy", "acknowledge"], ["wait", "peek"], ["think", "ponder"]];
      const choices = expressions.filter(([face]) => face !== this.lastExpression);
      const [face, clip] = choices[Math.floor(Math.random() * choices.length)];
      this.lastExpression = face;
      this.launcherActing = true;
      this.bot.setFace(STATES[face].f);
      this.bot.play(clip);
      this.idleTimer = setTimeout(() => this.endLauncherExpression(), Math.max(1000, CLIP[clip].d));
    };
    this.idleTimer = setTimeout(perform, 3500 + Math.random() * 4000);
  }
  endLauncherExpression() {
    if (!this.launcherActing) return;
    clearTimeout(this.idleTimer);
    this.launcherActing = false;
    this.bot.stopClip();
    this.bot.setFace(STATES.idle.f);
    this.scheduleLauncherExpression();
  }
  watchPointer(button, options) {
    let tracking = false, pointer = null, frame = 0;
    const gaze = (x, y) => {
      if (!motion.matches && this.bot) this.bot.gaze(x, y);
    };
    const centerEyes = () => {
      if (tracking) gaze(0, 0);
      tracking = false;
    };
    const reset = () => {
      pointer = null;
      centerEyes();
    };
    const update = () => {
      frame = 0;
      if (!pointer || !this.bot || motion.matches) return;
      const rect = button.getBoundingClientRect();
      const x = pointer.x - rect.left - rect.width / 2;
      const y = pointer.y - rect.top - rect.height / 2;
      if (!rect.width) return centerEyes();
      const distance = Math.hypot(x, y, rect.width / 2);
      tracking = true;
      gaze(x / distance, y / distance);
    };
    const schedule = () => {
      if (pointer && !frame) frame = requestAnimationFrame(update);
    };
    document.addEventListener("pointermove", event => {
      if (event.pointerType !== "mouse" || !this.bot || motion.matches) return reset();
      this.lastPointerMove = performance.now();
      this.endLauncherExpression();
      pointer = { x:event.clientX, y:event.clientY };
      schedule();
    }, { ...options, passive:true });
    // The floating video can move the launcher even when the mouse stays still.
    const position = new MutationObserver(schedule);
    position.observe(document.documentElement, { attributes:true, attributeFilter:["style"] });
    window.addEventListener("resize", schedule, options);
    options.signal.addEventListener("abort", () => {
      position.disconnect();
      cancelAnimationFrame(frame);
    });
    button.addEventListener("pointerenter", event => {
      if (event.pointerType === "mouse") button.style.setProperty("--iris-tilt", event.clientX < button.getBoundingClientRect().left + button.offsetWidth / 2 ? "-3deg" : "3deg");
    }, options);
    button.addEventListener("focus", () => {
      if (button.matches(":focus-visible")) { tracking = true; gaze(0, -.7); }
    }, options);
    button.addEventListener("blur", reset, options);
    window.addEventListener("blur", reset, options);
    document.addEventListener("pointerout", event => { if (!event.relatedTarget) reset(); }, options);
  }
}
customElements.define("iris-ghost", IrisGhost);
export { CLIP, STATES };
