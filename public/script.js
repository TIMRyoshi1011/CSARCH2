function showPage(page) {
    const pages = ['convertion', 'rounding', 'arithmetic'];
    pages.forEach((p) => {
    const isActive = p === page;
    document.getElementById('page-' + p).classList.toggle('hidden', !isActive);
    document.getElementById('tab-' + p).classList.toggle('active', isActive);
    });
}

function showFormat(format) {
    const isDecimal = format === 'decimal';
    document.getElementById('results-decimal').classList.toggle('hidden', !isDecimal);
    document.getElementById('results-binary').classList.toggle('hidden', isDecimal);
    document.getElementById('btn-decimal').classList.toggle('active', isDecimal);
    document.getElementById('btn-binary').classList.toggle('active', !isDecimal);
    document.getElementById('sig-label').textContent = isDecimal
    ? 'Significant digits to keep'
    : 'Significant bits to keep';
}

function toggleGroup(activeId, inactiveId) {
    document.getElementById(activeId).classList.add('active');
    document.getElementById(inactiveId).classList.remove('active');
}