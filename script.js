document.addEventListener('DOMContentLoaded', () => {
    // Add a subtle parallax effect to sections
    window.addEventListener('scroll', () => {
        document.querySelectorAll('.glass-effect').forEach(section => {
            const speed = 0.5;
            const rect = section.getBoundingClientRect();
            const scroll = window.pageYOffset;
            if (rect.top <= window.innerHeight && rect.bottom >= 0) {
                section.style.transform = `translateY(${scroll * speed * 0.1}px)`;
            }
        });
    });

    // Get the button element
    const contactBtn = document.getElementById('contactBtn');

    // Add click event listener with a modern notification
    contactBtn.addEventListener('click', () => {
        // Create a notification element
        const notification = document.createElement('div');
        notification.style.cssText = `
            position: fixed;
            top: 20px;
            right: 20px;
            background: rgba(187, 134, 252, 0.9);
            color: #121212;
            padding: 15px 25px;
            border-radius: 10px;
            box-shadow: 0 4px 12px rgba(0,0,0,0.3);
            transform: translateX(120%);
            transition: transform 0.3s ease;
            z-index: 1000;
        `;
        notification.textContent = 'Message sent to the void! 🌌';
        document.body.appendChild(notification);

        // Animate notification
        setTimeout(() => notification.style.transform = 'translateX(0)', 100);
        setTimeout(() => {
            notification.style.transform = 'translateX(120%)';
            setTimeout(() => notification.remove(), 300);
        }, 3000);
    });

    // Add smooth scrolling for navigation
    document.querySelectorAll('nav a').forEach(anchor => {
        anchor.addEventListener('click', function(e) {
            e.preventDefault();
            const sectionId = this.getAttribute('href');
            document.querySelector(sectionId).scrollIntoView({
                behavior: 'smooth'
            });
        });
    });
});