const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

// Exact damped oscillator step. Retargeting keeps the current position and velocity.
function createSpring(decay, frequency, render) {
    let value = 0, velocity = 0, target = 0, frame = 0, lastTime = 0;
    function tick(now) {
        const dt = Math.max(0, now - lastTime) / 1000;
        lastTime = Math.max(lastTime, now);
        const offset = value - target;
        const envelope = Math.exp(-decay * dt);
        const cos = Math.cos(frequency * dt);
        const sin = Math.sin(frequency * dt) / frequency;
        const stiffness = decay * decay + frequency * frequency;
        value = target + envelope * (offset * cos + (velocity + decay * offset) * sin);
        velocity = envelope * (velocity * cos - (stiffness * offset + decay * velocity) * sin);
        if (reducedMotion.matches || (Math.abs(value - target) < .001 && Math.abs(velocity) < .02)) {
            value = target;
            velocity = frame = 0;
        } else {
            frame = requestAnimationFrame(tick);
        }
        render(value, velocity);
    }
    return (next, impulse = 0) => {
        target = next;
        if (reducedMotion.matches) {
            cancelAnimationFrame(frame);
            value = target;
            velocity = frame = 0;
            render(value, 0);
            return;
        }
        velocity += impulse;
        if (!frame) {
            lastTime = performance.now();
            frame = requestAnimationFrame(tick);
        }
    };
}

const buttonSprings = new WeakMap();
document.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    const button = event.target.closest('.btn, .settings-btn');
    if (!button || button.disabled) return;

    const rect = button.getBoundingClientRect();
    const listeners = new AbortController();
    const {signal} = listeners;
    let spring = buttonSprings.get(button);
    if (!spring) {
        spring = createSpring(29, 22, pressure => {
            button.style.transform = pressure ? `scale(${1 + pressure * .024})` : '';
        });
        buttonSprings.set(button, spring);
    }
    function light(pointer) {
        if (pointer.pointerId !== event.pointerId) return;
        button.style.setProperty('--press-x', (pointer.clientX - rect.left) + 'px');
        button.style.setProperty('--press-y', (pointer.clientY - rect.top) + 'px');
    }
    function release(pointer) {
        if (pointer.pointerId != null && pointer.pointerId !== event.pointerId) return;
        listeners.abort();
        spring(0);
    }
    light(event);
    if (reducedMotion.matches) return;
    spring(1, 16);
    window.addEventListener('pointermove', light, {signal, passive:true});
    window.addEventListener('pointerup', release, {signal, capture:true});
    window.addEventListener('pointercancel', release, {signal, capture:true});
    window.addEventListener('blur', release, {signal});
    window.addEventListener('pagehide', release, {signal});
}, {passive:true});
