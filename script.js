document.addEventListener('DOMContentLoaded', () => {
    // Portfolio tracking
    let portfolioData = {
        labels: [],
        balance: [],
        playCount: 0,
        lastUpdateTime: Date.now()
    };

    // Initialize chart
    const ctx = document.getElementById('portfolioChart').getContext('2d');
    const portfolioChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: portfolioData.labels,
            datasets: [
                {
                    label: 'Balance',
                    data: portfolioData.balance,
                    borderColor: '#00ff88',
                    backgroundColor: 'rgba(0, 255, 136, 0.1)',
                    tension: 0.6,
                    fill: true,
                    borderWidth: 2
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: {
                duration: 0
            },
            scales: {
                y: {
                    grid: {
                        color: 'rgba(255, 255, 255, 0.1)'
                    },
                    ticks: {
                        color: '#8686ac'
                    }
                },
                x: {
                    grid: {
                        color: 'rgba(255, 255, 255, 0.1)'
                    },
                    ticks: {
                        color: '#8686ac'
                    }
                }
            },
            plugins: {
                legend: {
                    display: false
                }
            },
            animation: {
                duration: 200  // Faster animations for smoother updates
            }
        }
    });

    // Auto-play state
    let autoPlayState = {
        remainingClicks: 0,
        isPlaying: false,
        interval: null,
        speed: 1000, // milliseconds between clicks
        betAmount: 10 // Store the bet amount for auto-play
    };

    // Pricing configuration
    const pricing = {
        basePrice: 5, // coins per click
        getDiscount: (clicks) => {
            if (clicks >= 1000) return 0.15;      // 15% discount
            else if (clicks >= 500) return 0.10;   // 10% discount
            else if (clicks >= 100) return 0.05;   // 5% discount
            return 0;
        },
        calculatePrice: (clicks) => {
            const discount = pricing.getDiscount(clicks);
            const baseTotal = clicks * pricing.basePrice;
            return Math.floor(baseTotal * (1 - discount));
        }
    };

    // Footer close functionality
    const footer = document.getElementById('footer');
    const closeFooterBtn = document.getElementById('closeFooter');
    
    closeFooterBtn.addEventListener('click', () => {
        footer.classList.remove('footer-visible');
        setTimeout(() => {
            footer.style.display = 'none';
        }, 300);
    });

    // Game state
    let state = {
        balance: 1000,
        totalPlays: 0,
        totalSpent: 0,
        totalWon: 0,
        bestWin: 0,
        wins: 0
    };

    // Prize configuration with EV calculation
    const prizes = [
        { amount: 1000000, probability: 0.00001 },
        { amount: 100000, probability: 0.0001 },
        { amount: 10000, probability: 0.001 },
        { amount: 1000, probability: 0.01 },
        { amount: 100, probability: 0.1 },
        { amount: 10, probability: 0.2 },
        { amount: 0, probability: 0.68889 }
    ];

    // Get DOM elements
    const playButton = document.getElementById('playButton');
    const betInput = document.getElementById('betAmount');
    const balanceDisplay = document.getElementById('balance');
    const totalPlaysDisplay = document.getElementById('totalPlays');
    const lastWinDisplay = document.getElementById('lastWin');
    const bestWinDisplay = document.getElementById('bestWin');
    const totalSpentDisplay = document.getElementById('totalSpent');
    const totalWonDisplay = document.getElementById('totalWon');
    const netProfitDisplay = document.getElementById('netProfit');
    const winRateDisplay = document.getElementById('winRate');

    // Calculate expected value
    const calculateEV = (bet) => {
        return prizes.reduce((ev, prize) => {
            return ev + (prize.amount * prize.probability);
        }, 0) * (bet / 10); // Scale EV based on bet amount
    };

    // Play game function
    const play = () => {
        const bet = parseInt(betInput.value) || 0;
        
        // Validate bet
        if (bet <= 0) {
            showNotification('Please enter a valid bet amount!', 'danger');
            return;
        }
        
        if (bet > state.balance) {
            showNotification('Insufficient balance!', 'danger');
            return;
        }

        // Update state
        state.balance -= bet;
        state.totalPlays++;
        state.totalSpent += bet;

        // Generate random number and determine prize
        const rand = Math.random();
        let cumulativeProbability = 0;
        let win = 0;

        // Determine prize
        for (const prize of prizes) {
            cumulativeProbability += prize.probability;
            if (rand < cumulativeProbability) {
                win = prize.amount * (bet / 10);
                break;
            }
        }

        // Update balance and stats
        state.balance += win;
        state.totalWon += win;
        state.bestWin = Math.max(state.bestWin, win);
        if (win > 0) state.wins++;

        // Update displays
        balanceDisplay.textContent = state.balance;
        totalPlaysDisplay.textContent = state.totalPlays;
        lastWinDisplay.textContent = win;
        bestWinDisplay.textContent = state.bestWin;
        totalSpentDisplay.textContent = state.totalSpent;
        totalWonDisplay.textContent = state.totalWon;
        netProfitDisplay.textContent = state.totalWon - state.totalSpent;
        winRateDisplay.textContent = ((state.wins / state.totalPlays) * 100).toFixed(1) + '%';

        // Update portfolio data
        portfolioData.playCount++;
        
        // Update chart based on time passed or significant wins
        const currentTime = Date.now();
        const timeSinceLastUpdate = currentTime - portfolioData.lastUpdateTime;
        
        if (timeSinceLastUpdate >= 100 || win > 1000) { // Update every 100ms or on big wins
            portfolioData.lastUpdateTime = currentTime;
            portfolioData.labels.push(portfolioData.labels.length + 1);
            portfolioData.balance.push(state.balance);

            // Keep last 50 data points for smoother appearance during fast play
            if (portfolioData.labels.length > 50) {
                portfolioData.labels.shift();
                portfolioData.balance.shift();
            }
            
            // Ensure smooth chart updates
            portfolioChart.update('none'); // Use 'none' mode for faster updates

            portfolioChart.update();
        }

        // Show result notification
        showNotification(win > 0 ? `Won ${win} coins!` : 'Try again!', win > 0 ? 'success' : 'danger');
    };

    // Notification function
    const showNotification = (message, type) => {
        const notification = document.createElement('div');
        notification.className = `notification ${type}`;
        notification.textContent = message;
        document.body.appendChild(notification);
        setTimeout(() => notification.remove(), 2000);
    };

    // Initialize displays
    balanceDisplay.textContent = state.balance;
    totalPlaysDisplay.textContent = state.totalPlays;
    lastWinDisplay.textContent = '-';
    bestWinDisplay.textContent = state.bestWin;
    totalSpentDisplay.textContent = state.totalSpent;
    totalWonDisplay.textContent = state.totalWon;
    netProfitDisplay.textContent = state.totalWon - state.totalSpent;
    winRateDisplay.textContent = '0%';

    // Auto-play functionality
    const packageButtons = document.querySelectorAll('.package-btn');
    const customAmountDiv = document.querySelector('.custom-amount');
    const customClicksInput = document.getElementById('customClicks');
    const confirmCustomBtn = document.getElementById('confirmCustom');
    const selectedClicksDisplay = document.getElementById('selectedClicks');
    const pricePerClickDisplay = document.getElementById('pricePerClick');
    const totalPriceDisplay = document.getElementById('totalPrice');
    const discountDisplay = document.getElementById('discountAmount');
    const purchaseButton = document.getElementById('purchaseAutoplay');
    const remainingClicksDisplay = document.getElementById('remainingClicks');
    const speedSlider = document.getElementById('playSpeed');
    const speedValueDisplay = document.getElementById('speedValue');

    let selectedClicks = 0;

    // Update price information
    const updatePriceInfo = (clicks) => {
        const discount = pricing.getDiscount(clicks) * 100;
        const totalPrice = pricing.calculatePrice(clicks);
        const pricePerClick = totalPrice / clicks;

        selectedClicksDisplay.textContent = clicks;
        pricePerClickDisplay.textContent = pricePerClick.toFixed(2);
        totalPriceDisplay.textContent = totalPrice;
        discountDisplay.textContent = discount.toFixed(1);
    };

    // Package button click handlers
    packageButtons.forEach(btn => {
        btn.addEventListener('click', () => {
            packageButtons.forEach(b => b.classList.remove('selected'));
            btn.classList.add('selected');

            if (btn.classList.contains('custom')) {
                customAmountDiv.style.display = 'flex';
                selectedClicks = 0;
            } else {
                customAmountDiv.style.display = 'none';
                selectedClicks = parseInt(btn.dataset.clicks);
                updatePriceInfo(selectedClicks);
            }
        });
    });

    // Custom amount handlers
    confirmCustomBtn.addEventListener('click', () => {
        const amount = parseInt(customClicksInput.value);
        if (amount >= 10) {
            selectedClicks = amount;
            updatePriceInfo(amount);
        } else {
            showNotification('Minimum 10 clicks required', 'danger');
        }
    });

    // Speed slider handler
    speedSlider.min = "1";
    speedSlider.max = "50";
    speedSlider.value = "1";
    
    speedSlider.addEventListener('input', () => {
        const clicksPerSecond = parseInt(speedSlider.value);
        const speed = 1000 / clicksPerSecond; // Convert to milliseconds
        autoPlayState.speed = speed;
        speedValueDisplay.textContent = `${clicksPerSecond} click/sec`;
        
        if (autoPlayState.isPlaying) {
            clearInterval(autoPlayState.interval);
            startAutoPlay();
        }
    });

    // Purchase button handler
    purchaseButton.addEventListener('click', () => {
        if (selectedClicks <= 0) {
            showNotification('Please select number of clicks', 'danger');
            return;
        }

        const totalPrice = pricing.calculatePrice(selectedClicks);
        if (totalPrice > state.balance) {
            showNotification('Insufficient balance for auto-play package!', 'danger');
            return;
        }

        // Store the current bet amount for auto-play
        autoPlayState.betAmount = parseInt(betInput.value) || 10;

        state.balance -= totalPrice;
        autoPlayState.remainingClicks += selectedClicks;
        remainingClicksDisplay.textContent = autoPlayState.remainingClicks;
        balanceDisplay.textContent = state.balance;
        
        showNotification(`Purchased ${selectedClicks} auto-clicks with ${autoPlayState.betAmount} coins bet!`, 'success');
        
        if (!autoPlayState.isPlaying) {
            startAutoPlay();
        }
    });

    // Auto-play function
    const startAutoPlay = () => {
        if (autoPlayState.remainingClicks <= 0) {
            autoPlayState.isPlaying = false;
            return;
        }

        autoPlayState.isPlaying = true;
        autoPlayState.interval = setInterval(() => {
            if (autoPlayState.remainingClicks <= 0) {
                clearInterval(autoPlayState.interval);
                autoPlayState.isPlaying = false;
                return;
            }

            play();
            autoPlayState.remainingClicks--;
            remainingClicksDisplay.textContent = autoPlayState.remainingClicks;
        }, autoPlayState.speed);
    };

    // Add original event listeners
    playButton.addEventListener('click', play);
    betInput.addEventListener('input', () => {
        const value = parseInt(betInput.value) || 10;
        playButton.textContent = `PLAY (${value} coins)`;
    });

    // Initialize remaining clicks display
    remainingClicksDisplay.textContent = autoPlayState.remainingClicks;
});