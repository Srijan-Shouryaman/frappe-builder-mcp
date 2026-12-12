(function (registry) {
  registry["parallax-y"] = function (el, opts, gsap) {
    var speed = typeof opts.speed === "number" ? opts.speed : -60;
    var scrub = typeof opts.scrub === "number" ? opts.scrub : 0.6;
    var start = typeof opts.start === "string" ? opts.start : "top bottom";
    var end = typeof opts.end === "string" ? opts.end : "bottom top";

    gsap.to(el, {
      y: speed,
      ease: "none",
      scrollTrigger: {
        trigger: el,
        start: start,
        end: end,
        scrub: scrub,
      },
    });
  };
})(window.__FBMCP_GSAP_EFFECTS = window.__FBMCP_GSAP_EFFECTS || {});
