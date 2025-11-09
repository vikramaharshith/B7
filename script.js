document.addEventListener('DOMContentLoaded', () => {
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
        const bet = parseInt(betInput.value);
        if (bet > state.balance) {
            showNotification('Insufficient balance!', 'danger');
            return;
        }

        // Update state
        state.balance -= bet;
        state.totalPlays++;
        state.totalSpent += bet;

        // Generate random number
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

    // Add event listeners
    playButton.addEventListener('click', play);
    betInput.addEventListener('input', () => {
        playButton.textContent = `PLAY (${betInput.value} coins)`;
    });
});