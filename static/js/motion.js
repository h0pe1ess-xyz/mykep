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
        if (!frame && next === value && !impulse) return;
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

function createButtonMotion(button) {
    const paired = button.closest('.confirm-actions, .button-group');
    const limit = paired ? 3 : 5;
    let x = 0, y = 0, pressure = 0;
    function render() {
        const scale = 1 + pressure * (paired ? .016 : .024);
        const stretch = (Math.abs(x) - Math.abs(y)) * .002;
        button.style.transform = x || y || pressure
            ? `translate3d(${x}px, ${y}px, 0) scale(${scale + stretch}, ${scale - stretch})` : '';
    }
    function axis(max, setPosition) {
        const spring = createSpring(36, 18, value => {
            const position = Math.max(-max, Math.min(max, value));
            setPosition(position);
            render();
        });
        return distance => spring(max * Math.tanh(distance / 32));
    }
    return {
        horizontal: axis(limit, value => { x = value; }),
        vertical: axis(2, value => { y = value; }),
        press: createSpring(29, 22, value => {
            pressure = value;
            render();
        })
    };
}

const buttonSprings = new WeakMap();
document.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    const button = event.target.closest('.btn, .settings-btn');
    if (!button || button.disabled || reducedMotion.matches) return;

    const rect = button.getBoundingClientRect();
    const listeners = new AbortController();
    const {signal} = listeners;
    let motion = buttonSprings.get(button);
    if (!motion) {
        motion = createButtonMotion(button);
        buttonSprings.set(button, motion);
    }
    function move(pointer) {
        if (pointer.pointerId !== event.pointerId) return;
        motion.horizontal(pointer.clientX - event.clientX);
        motion.vertical(pointer.clientY - event.clientY);
        button.style.setProperty('--press-x', (pointer.clientX - rect.left) + 'px');
        button.style.setProperty('--press-y', (pointer.clientY - rect.top) + 'px');
    }
    function release(pointer) {
        if (pointer.pointerId != null && pointer.pointerId !== event.pointerId) return;
        listeners.abort();
        motion.press(0);
        motion.horizontal(0);
        motion.vertical(0);
    }
    move(event);
    motion.press(1, 16);
    window.addEventListener('pointermove', move, {signal, passive:true});
    window.addEventListener('pointerup', release, {signal, capture:true});
    window.addEventListener('pointercancel', release, {signal, capture:true});
    window.addEventListener('blur', release, {signal});
    window.addEventListener('pagehide', release, {signal});
}, {passive:true});
