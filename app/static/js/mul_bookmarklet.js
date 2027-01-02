(() => {
    const html = document.documentElement.innerHTML;
    const uid = (html.match(/data-(?:sheet|buy)-uid="([0-9A-Z]{10})"/)
        || html.match(/MULForce[^'"<]{0,20}'([0-9A-Z]{10})'/) || [])[1];
    const heading = [...document.querySelectorAll('h3')]
        .find(h => h.textContent.trim() === 'Alpha Strike Stats');
    if (!uid || !heading) {
        alert('Open a unit page on the Master Unit List first.');
        return;
    }
    const walker = document.createTreeWalker(heading.parentElement, NodeFilter.SHOW_TEXT);
    const tokens = [];
    while (walker.nextNode()) {
        if (walker.currentNode.parentElement.closest('.an')) continue;
        const token = walker.currentNode.textContent.trim();
        if (token) tokens.push(token);
    }
    const copy = JSON.stringify({ uid, tokens });
    const ask = () => window.prompt('Copy this, then paste it into MechBay:', copy);
    if (navigator.clipboard) {
        navigator.clipboard.writeText(copy)
            .then(() => alert('Stats copied. Paste them into MechBay.'), ask);
    } else {
        ask();
    }
})();
