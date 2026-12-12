(function (registry) {
  registry["fade-up"] = function (el, opts, gsap) {
    var y = typeof opts.y === "number" ? opts.y : 32;
    var duration = typeof opts.duration === "number" ? opts.duration : 0.75;
    var delay = typeof opts.delay === "number" ? opts.delay : 0;
    var stagger = typeof opts.stagger === "number" ? opts.stagger : 0;
    var ease = typeof opts.ease === "string" ? opts.ease : "power3.out";
    var start = typeof opts.start === "string" ? opts.start : "top 85%";

    var targets = stagger > 0 && el.children.length > 0 ? el.children : el;
    gsap.from(targets, {
      y: y,
      opacity: 0,
      duration: duration,
      delay: delay,
      stagger: stagger > 0 ? stagger : undefined,
      ease: ease,
      clearProps: "transform,opacity",
      scrollTrigger: {
        trigger: el,
        start: start,
        once: true,
      },
    });
  };
})(window.__FBMCP_GSAP_EFFECTS = window.__FBMCP_GSAP_EFFECTS || {});
