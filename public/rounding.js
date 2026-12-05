
(function () {
    'use strict';

    function buildNumber(base, sign, intPart, fracPart, shift) {
        const all = intPart + fracPart;
        const first = all.search(/[1-9]/);        
        if (first === -1) {
            return { base, sign, digits: [], exp: 0, isZero: true, special: null };
        }
        const digits = all.slice(first).split('').map(Number);
        const exp = intPart.length - 1 - first + shift;
        return { base, sign, digits, exp, isZero: false, special: null };
    }

    function parseNumber(text, format) {
        const s = String(text).replace(/\s+/g, '');
        if (s === '') throw new Error('Please enter a number.');

        let m = s.match(/^([+-]?)(inf|infinity|∞)$/i);
        if (m) return { base: format === 'binary' ? 2 : 10, sign: m[1] === '-' ? -1 : 1, special: 'inf' };
        if (/^[+-]?nan$/i.test(s)) return { base: format === 'binary' ? 2 : 10, sign: 1, special: 'nan' };

        if (format === 'binary') {
            m = s.match(/^([+-]?)([01]*)(?:\.([01]*))?(?:[x*×]2\^([+-]?\d+))?$/i);
            if (!m || (m[2] + (m[3] || '')) === '') {
                throw new Error('Invalid binary number. Use only 0 and 1 with an optional radix point, e.g. 1.0110101 or 1.01x2^-3.');
            }
            return buildNumber(2, m[1] === '-' ? -1 : 1, m[2], m[3] || '', parseInt(m[4] || '0', 10));
        }

        
        m = s.match(/^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i);
        if (!m || (m[2] + (m[3] || '')) === '') {
            throw new Error('Invalid decimal number. Example inputs: 2.71828, -0.7783, 1300, 6.02e23.');
        }
        return buildNumber(10, m[1] === '-' ? -1 : 1, m[2], m[3] || '', parseInt(m[4] || '0', 10));
    }

    function compareToHalf(discarded, base) {
        if (discarded.length === 0) return -1;      
        const half = base / 2;                      
        if (discarded[0] > half) return 1;
        if (discarded[0] < half) return -1;
        return discarded.slice(1).some(d => d !== 0) ? 1 : 0;
    }

    function addOneUnit(kept, exp, base) {
        const digits = kept.slice();
        let i = digits.length - 1;
        while (i >= 0) {
            digits[i] += 1;
            if (digits[i] < base) return { digits, exp };
            digits[i] = 0;                          
            i--;
        }
        digits.unshift(1);
        digits.pop();
        return { digits, exp: exp + 1 };
    }

    const METHODS = {
        trunc: {
            title: 'Truncation',
            direction: 'toward 0',
            decide(c) {
                return { up: false, why: c.inexact
                    ? 'Drop the extra ' + c.unit + 's. Always moves toward zero.'
                    : 'Drop the extra ' + c.unit + 's. ' + c.exactNote };
            }
        },
        up: {
            title: 'Round up',
            direction: 'toward +∞',
            decide(c) {
                if (!c.inexact) return { up: false, why: 'Toward +∞. ' + c.exactNote };
                return c.sign > 0
                    ? { up: true, why: 'Toward +∞. Any discarded value bumps the last ' + c.unit + '.' }
                    : { up: false, why: 'Toward +∞. Same as chopping for negative numbers.' };
            }
        },
        down: {
            title: 'Round down',
            direction: 'toward −∞',
            decide(c) {
                if (!c.inexact) return { up: false, why: 'Toward −∞. ' + c.exactNote };
                return c.sign < 0
                    ? { up: true, why: 'Toward −∞. Any discarded value bumps the last ' + c.unit + ' (away from zero).' }
                    : { up: false, why: 'Toward −∞. Same as chopping for positive numbers.' };
            }
        },
        rtne: {
            title: 'Round to nearest, ties to even',
            direction: 'nearest, ties to even',
            decide(c) {
                if (!c.inexact) return { up: false, why: c.exactNote };
                const pos = c.sign > 0;
                if (c.half > 0) return { up: true,
                    why: 'Discarded ' + c.disc + ' is above half (' + c.halfText + '), so it rounds ' + (pos ? 'up.' : 'away from zero.') };
                if (c.half < 0) return { up: false,
                    why: 'Discarded ' + c.disc + ' is below half (' + c.halfText + '), so it rounds ' + (pos ? 'down.' : 'toward zero.') };
                return c.lastKept % 2 === 0
                    ? { up: false, why: 'Discarded ' + c.disc + ' is exactly half, a tie. Last ' + c.unit + ' ' + c.lastKept + ' is already even, so it stays.' }
                    : { up: true, why: 'Discarded ' + c.disc + ' is exactly half, a tie. Last ' + c.unit + ' ' + c.lastKept + ' is odd, so it rounds to the even neighbour.' };
            }
        }
    };

    function shorten(text) {
        return text.length > 12 ? text.slice(0, 10) + '…' : text;
    }

    function roundSig(num, n, method) {
        const rule = METHODS[method];
        if (!rule) throw new Error('Unknown rounding method: ' + method);

        if (num.special) return Object.assign({}, num, { why: 'Special value, so every method leaves it unchanged.' });
        if (num.isZero) {
            return { base: num.base, sign: 1, digits: new Array(n).fill(0), exp: 0, isZero: true, special: null, why: 'Zero is exact, so no change.' };
        }

        
        const kept = num.digits.slice(0, n);
        while (kept.length < n) kept.push(0);      
        const discarded = num.digits.slice(n);
        const inexact = discarded.some(d => d !== 0);
        const half = compareToHalf(discarded, num.base);

        const halfDigit = String(num.base / 2);    
        const decision = rule.decide({
            sign: num.sign, inexact, half, lastKept: kept[n - 1],
            disc: shorten(discarded.join('')),
            halfText: shorten(halfDigit + '0'.repeat(Math.max(discarded.length - 1, 0))),
            unit: num.base === 2 ? 'bit' : 'digit',
            exactNote: discarded.length
                ? 'Discarded ' + shorten(discarded.join('')) + ' is zero, so no change.'
                : 'Nothing is discarded, so no change.'
        });
        let digits = kept, exp = num.exp;
        if (decision.up) ({ digits, exp } = addOneUnit(kept, num.exp, num.base));

        return { base: num.base, sign: num.sign, digits, exp, isZero: false, special: null, why: decision.why };
    }

    function roundAll(num, n) {
        const results = {};
        Object.keys(METHODS).forEach(k => { results[k] = roundSig(num, n, k); });
        const breakdown = (num.special || num.isZero) ? null : splitInput(num, n);
        return { results, breakdown };
    }

    
    function toPositional(r) {
        if (r.special === 'nan') return 'NaN';
        if (r.special === 'inf') return (r.sign < 0 ? '−' : '+') + '∞';
        const s = r.digits.join('');
        const n = s.length;
        let out;
        if (r.exp >= n - 1) out = s + '0'.repeat(r.exp - n + 1);          
        else if (r.exp < 0) out = '0.' + '0'.repeat(-r.exp - 1) + s;      
        else out = s.slice(0, r.exp + 1) + '.' + s.slice(r.exp + 1);     
        return (r.sign < 0 && !r.isZero ? '-' : '') + out;
    }

    function toNormalized(r) {
        if (r.special) return null;
        const s = r.digits.join('');
        const mant = s.length > 1 ? s[0] + '.' + s.slice(1) : s;
        return { mantissa: (r.sign < 0 && !r.isZero ? '-' : '') + mant, base: r.base, exp: r.isZero ? 0 : r.exp };
    }

    const MAX_POSITIONAL_EXP = 20;
    function usePositional(r) {
        return r.special || Math.abs(r.exp) <= MAX_POSITIONAL_EXP;
    }

    function splitInput(num, n) {
        let text, suffix = null;
        if (usePositional(num)) {
            text = toPositional(num);
        } else {
            const norm = toNormalized(num);
            text = norm.mantissa;
            suffix = { base: norm.base, exp: norm.exp };
        }
        let seenNonZero = false, count = 0, cut = text.length;
        for (let i = 0; i < text.length; i++) {
            const ch = text[i];
            if (ch < '0' || ch > '9') continue;         
            if (!seenNonZero && ch !== '0') seenNonZero = true;   
            if (seenNonZero && ++count === n) { cut = i + 1; break; }
        }
        return { kept: text.slice(0, cut), discarded: text.slice(cut), suffix };
    }

    function normalizedNode(r) {
        const norm = toNormalized(r);
        const span = document.createElement('span');
        if (!norm) return span;
        span.appendChild(document.createTextNode(norm.mantissa + ' × ' + norm.base));
        const sup = document.createElement('sup');
        sup.textContent = String(norm.exp);
        span.appendChild(sup);
        return span;
    }

    function currentFormat() {
        const bin = document.getElementById('btn-binary');
        return bin && bin.classList.contains('active') ? 'binary' : 'decimal';
    }

    function showError(message) {
        const box = document.getElementById('round-error');
        if (!box) return;
        box.textContent = message || '';
        box.classList.toggle('hidden', !message);
    }

    function renderBreakdown(container, num, n, breakdown) {
        container.innerHTML = '';
        if (num.special) {
            container.textContent = num.special === 'nan'
                ? 'NaN (special case): there is nothing to round.'
                : toPositional(num) + ' (special case): there are no digits to round.';
        } else if (num.isZero) {
            container.textContent = '0 (special case): zero is exact.';
        } else {
            const kept = document.createElement('span');
            kept.className = 'round-input-kept';
            kept.textContent = breakdown.kept;
            const disc = document.createElement('span');
            disc.className = 'round-input-discarded';
            disc.textContent = breakdown.discarded;
            container.append(kept, disc);
            if (breakdown.suffix) {
                container.appendChild(document.createTextNode(' × ' + breakdown.suffix.base));
                const sup = document.createElement('sup');
                sup.textContent = String(breakdown.suffix.exp);
                container.appendChild(sup);
            }
        }
        container.classList.remove('hidden');
    }

    function renderCard(card, r) {
        const valueBox = card.querySelector('.round-value');
        const noteBox = card.querySelector('.round-note');
        const normBox = card.querySelector('.round-normalized');

        valueBox.textContent = '';
        if (usePositional(r)) valueBox.textContent = toPositional(r);
        else valueBox.appendChild(normalizedNode(r));

        if (normBox) normBox.textContent = '';   
        if (noteBox) noteBox.textContent = r.why;
    }

    function onRound() {
        const format = currentFormat();
        const numberText = document.getElementById('round-number-input').value;
        const nText = document.getElementById('sig-input').value.trim();
        const unit = format === 'binary' ? 'bits' : 'digits';

        showError('');
        let num, n;
        try {
            num = parseNumber(numberText, format);
            if (!/^\d+$/.test(nText) || parseInt(nText, 10) < 1) {
                throw new Error('Number of significant ' + unit + ' must be a whole number of at least 1.');
            }
            n = parseInt(nText, 10);
            if (n > 1000) throw new Error('Please use at most 1000 significant ' + unit + '.');
        } catch (err) {
            showError(err.message);
            return;
        }

        const { results, breakdown } = roundAll(num, n);
        const panel = document.getElementById('results-' + format);
        renderBreakdown(panel.querySelector('.round-breakdown'), num, n, breakdown);
        Object.keys(results).forEach(method => {
            const card = panel.querySelector('.round-card[data-method="' + method + '"]');
            if (card) renderCard(card, results[method]);
        });
    }

    function init() {
        const btn = document.getElementById('round-btn');
        if (!btn) return;                           
        btn.addEventListener('click', onRound);

        ['round-number-input', 'sig-input'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.addEventListener('keydown', e => { if (e.key === 'Enter') onRound(); });
        });

        const setHint = () => {
            const input = document.getElementById('round-number-input');
            input.placeholder = currentFormat() === 'binary'
                ? 'e.g. 1.0110101 or 0.100101110'
                : 'e.g. 2.71828 or -0.7783';
            showError('');
        };
        ['btn-decimal', 'btn-binary'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.addEventListener('click', setHint);
        });
        setHint();
    }

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
        else init();
    }

    const api = { parseNumber, roundSig, roundAll, splitInput, toPositional, toNormalized, compareToHalf, METHODS };
    if (typeof window !== 'undefined') window.Rounding = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
